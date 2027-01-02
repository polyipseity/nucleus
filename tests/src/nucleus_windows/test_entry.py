"""The Windows apply entry: privilege refusal, UAC re-launch, and Machine scope."""

from pathlib import Path

import pytest

from nucleus import Invocation
from nucleus.core import cli as core_cli
from nucleus.core import jsonio, sudo
from nucleus.core.cli import Parsed
from nucleus_windows import entry

"""Public API of this module."""
__all__: tuple[str, ...] = ()


def _invocation(*arguments: str) -> Invocation:
    """Return an apply invocation carrying ``arguments``."""
    return Invocation("apply", arguments, frozenset(), {})


def test_no_arguments_apply_for_the_session_user():
    """An entry with no options runs the apply with the apply's own defaults."""
    options = entry._parse(())
    assert options is not None
    assert options.users == ()
    assert options.config_files == ()
    assert options.switches == frozenset()
    assert options.min_free_bytes == ""
    assert options.verbose == ()
    assert options.params_json is None


def test_a_repeated_user_and_config_file_are_all_kept():
    """Both value flags are repeatable, and the order given is the order kept."""
    options = entry._parse(
        ("--user", "first", "--config-file", "system/env.dsc.yml", "--user", "second")
    )
    assert options is not None
    assert options.users == ("first", "second")
    assert options.config_files == ("system/env.dsc.yml",)


def test_empty_user_and_config_file_values_are_refused():
    """An explicitly empty repeated value is a usage error."""
    for arguments in (("--user=",), ("--config-file=",)):
        assert entry.main(_invocation(*arguments)) == 2


def test_every_switch_is_carried_to_the_apply():
    """A no-value flag reaches the convergence as the same flag."""
    options = entry._parse(entry._SWITCHES)
    assert options is not None
    assert options.switches == frozenset(entry._SWITCHES)


def test_status_subcommand_dispatches_the_parsed_status_options(
    monkeypatch: pytest.MonkeyPatch,
):
    """``status --json`` reaches the shared status handler already parsed once."""
    seen: list[Parsed] = []
    monkeypatch.setattr(entry, "run_status", lambda parsed: seen.append(parsed) or 0)
    assert entry.main(_invocation("status", "--json", "--history", "2")) == 0
    assert len(seen) == 1
    assert seen[0].command == ("status",)
    assert seen[0].values == {"json": True, "history": "2"}


def test_a_removed_action_flag_is_an_unknown_option(capsys):
    """The dropped ``--action`` flag is an undeclared option with exit 2."""
    for action in ("apply", "status", "mystery"):
        assert entry.main(_invocation("--action", action)) == 2
    captured = capsys.readouterr()
    assert "unknown option '--action'" in captured.err
    assert "usage: nucleus apply" in captured.err


@pytest.mark.parametrize(
    ("prefix", "field", "expected"),
    (
        ((("user", "alice"),), "users", ("alice",)),
        ((("min-free-bytes", "123"),), "min_free_bytes", "123"),
        (
            (("verbose", True),),
            "verbose",
            ("pre-apply", "apply", "post-apply", "manual"),
        ),
        (
            (("verbose", "pre-apply"), ("verbose", "apply")),
            "verbose",
            ("pre-apply", "apply"),
        ),
    ),
)
def test_pre_command_options_reach_the_real_entry_handler(
    prefix: tuple[tuple[str, core_cli.OptionValue], ...],
    field: str,
    expected: object,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Pre-command options reach the real Windows entry handler's parsed options."""
    seen: list[entry._Options] = []

    def capture(options: entry._Options) -> int:
        """Record the options instead of checking elevation or launching."""
        seen.append(options)
        return 0

    monkeypatch.setattr(entry, "_apply", capture)
    invocation = Invocation("apply", (), frozenset(), {}, prefix=prefix)
    assert entry.main(invocation) == 0
    assert len(seen) == 1
    assert getattr(seen[0], field) == expected


def test_help_answers_the_shared_usage_text(capsys):
    """``-h`` prints the shared Windows apply usage and exits zero."""
    assert entry.main(_invocation("-h")) == 0
    out = capsys.readouterr().out
    assert out == core_cli.render_help(entry.COMMAND_SPEC)
    assert "usage: nucleus apply" in out
    assert "status" in out
    assert "health-check" not in out
    assert "audit-store" not in out
    assert "--params-json" not in out
    assert "--min-free-bytes" in out
    assert "Require this many free bytes on the system drive (default: " in out
    assert "--user                 <NAME>..." in out
    assert "--verbose              [<PHASE[,PHASE...]>]..." in out
    assert out == (
        Path(entry.__file__).with_name("apply-usage.txt").read_text(encoding="utf-8")
    )


def test_a_value_flag_without_a_value_is_refused():
    """A dangling flag is a usage error, not an empty username."""
    assert entry._parse(("--user",)) is None


def test_an_unknown_argument_is_refused():
    """An argument this entry does not own never reaches a step."""
    assert entry._parse(("--mystery",)) is None


def test_a_usage_error_exits_two():
    """A refused command line reports the usage status, not a convergence one."""
    assert entry.main(_invocation("--mystery")) == 2


def test_the_hidden_params_option_is_parseable_for_the_script_entry(tmp_path: Path):
    """The internal params document is accepted directly and stays out of help."""
    path = tmp_path / "params.json"
    options = entry._parse(("--params-json", str(path)))
    assert options is not None
    assert options.params_json == path
    assert "--params-json" not in core_cli.render_help(entry.COMMAND_SPEC)


def test_the_parameters_round_trip_through_the_document():
    """The document the elevated session reads carries every value it was given."""
    values = entry._Values(
        users=("admin", "guest user"),
        config_files=("system/env.dsc.yml",),
        switches=frozenset({"--no-ai-sync", "--vm-setup"}),
        min_free_bytes="42",
        verbose=("pre-apply", "apply"),
    )
    document = entry._document(values)
    assert document["no_ai_sync"] is True
    assert document["replica_sync"] is False
    assert document["min_free_bytes"] == "42"
    assert document["verbose"] == ["pre-apply", "apply"]
    assert entry._values(jsonio.loads(jsonio.dumps(document))) == values


def test_a_document_that_is_no_object_is_refused():
    """A parameters document with the wrong shape stops the apply."""
    with pytest.raises(TypeError, match="not a JSON object"):
        entry._values([])


def test_a_document_with_no_name_list_is_refused():
    """A users entry that is not a list would converge an unknowable set."""
    with pytest.raises(TypeError, match="no users list"):
        entry._values(jsonio.loads('{"users": "admin"}'))


def test_a_document_with_a_non_string_name_is_refused():
    """A users entry that is not a name cannot reach the command line."""
    with pytest.raises(TypeError, match="no string"):
        entry._values(jsonio.loads('{"users": [1]}'))


def test_a_username_with_a_space_stays_one_argument():
    """Every value is its own argument, so a spaced username never splits."""
    arguments = entry._apply_arguments(
        entry._Values(
            users=("guest user",),
            switches=frozenset({"--vm-setup"}),
            min_free_bytes="7",
            verbose=("pre-apply", "apply"),
        )
    )
    assert arguments == (
        "--user",
        "guest user",
        "--vm-setup",
        "--min-free-bytes",
        "7",
        "--verbose=pre-apply",
        "--verbose=apply",
    )


def test_the_cancelled_prompt_reports_and_removes_the_document(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys
):
    """A re-launch that never started is an error, and leaves no parameters behind."""
    document = tmp_path / "params.json"
    document.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(entry, "_write_params", lambda values: document)
    monkeypatch.setattr(entry, "_elevate", lambda parameters: None)
    assert entry._relaunch(entry._Values()) == 1
    assert "User cancelled the UAC elevation prompt" in capsys.readouterr().err
    assert not document.exists()


def test_the_elevated_status_is_propagated_and_the_document_removed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """The elevated session's exit code is this entry's, on either outcome."""
    seen: list[str] = []
    document = tmp_path / "params.json"
    document.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(entry, "_write_params", lambda values: document)
    monkeypatch.setattr(
        entry,
        "_elevate",
        lambda parameters: seen.append(parameters) or 7,
    )
    assert entry._relaunch(entry._Values(users=("admin",))) == 7
    assert not document.exists()
    assert seen and str(document) in seen[0]


def test_an_elevated_session_converges_with_the_document(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """A session the entry re-launched reads its values, not its own command line."""
    document = tmp_path / "params.json"
    jsonio.write_atomic(
        document,
        {"users": ["guest user"], "config_files": [], "vm_setup": True},
    )
    seen: list[entry._Values] = []
    monkeypatch.setattr(entry.privilege, "is_administrator", lambda: True)
    monkeypatch.setattr(
        entry,
        "_converge",
        lambda values: seen.append(values) or 0,
    )
    assert entry.main(_invocation("--params-json", str(document))) == 0
    assert seen == [
        entry._Values(
            users=("guest user",),
            config_files=(),
            switches=frozenset({"--vm-setup"}),
        )
    ]


def test_an_unelevated_session_relaunches(monkeypatch: pytest.MonkeyPatch):
    """A regular user's session re-launches itself and reports what that session said."""
    monkeypatch.setattr(entry.privilege, "is_administrator", lambda: False)
    monkeypatch.setattr(entry.privilege, "is_interactive", lambda: True)
    seen: list[entry._Values] = []
    monkeypatch.setattr(entry, "_relaunch", lambda values: seen.append(values) or 5)
    assert entry.main(_invocation("--user", "admin", "--replica-sync")) == 5
    assert seen == [
        entry._Values(users=("admin",), switches=frozenset({"--replica-sync"}))
    ]


def test_an_unelevated_session_preserves_verbose_and_min_free(
    monkeypatch: pytest.MonkeyPatch,
):
    """The options that only apply parses survive the elevation re-launch."""
    monkeypatch.setattr(entry.privilege, "is_administrator", lambda: False)
    monkeypatch.setattr(entry.privilege, "is_interactive", lambda: True)
    seen: list[entry._Values] = []
    monkeypatch.setattr(entry, "_relaunch", lambda values: seen.append(values) or 0)
    assert entry.main(_invocation("--verbose=apply", "--min-free-bytes", "007")) == 0
    assert seen == [entry._Values(min_free_bytes="7", verbose=("apply",))]


def test_the_entry_stages_are_the_apply_stages() -> None:
    """The entry's verbose stages are the convergence's own roster."""
    assert entry._STAGES == entry.windows_apply._STAGES


def test_every_entry_stage_validates_through_the_apply_options() -> None:
    """Each stage the entry forwards reaches the convergence as a valid stage."""
    for stage in entry._STAGES:
        options = entry.windows_apply._options((f"--verbose={stage}",))
        assert options is not None
        assert options.verbose == (stage,)


def test_an_already_elevated_session_is_refused(
    monkeypatch: pytest.MonkeyPatch, capsys
):
    """An elevated apply is refused before any state change, not re-launched."""
    monkeypatch.setattr(entry.privilege, "is_administrator", lambda: True)
    monkeypatch.setattr(
        entry, "_relaunch", lambda values: pytest.fail("an elevated session relaunched")
    )
    assert entry.main(_invocation()) == 1
    assert "must not be run as Administrator" in capsys.readouterr().err


def test_the_convergence_records_its_environment_before_it_runs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """The checkout and host reach the convergence's own process and Machine scope."""
    recorded: list[Path] = []
    seen: list[Invocation] = []
    monkeypatch.setattr(entry.log_management, "repo_root", lambda: tmp_path)
    monkeypatch.setattr(entry, "_record_machine_repo_root", recorded.append)
    monkeypatch.setattr(
        entry.windows_apply, "main", lambda invocation: seen.append(invocation) or 0
    )
    monkeypatch.setenv("NUCLEUS_HOST", "stale")
    monkeypatch.setenv("NUCLEUS_REPO_ROOT", "stale")
    monkeypatch.delenv(sudo.NONINTERACTIVE_ENV, raising=False)
    assert entry._converge(entry._Values(users=("admin",))) == 0
    assert recorded == [tmp_path]
    assert entry.os.environ["NUCLEUS_REPO_ROOT"] == str(tmp_path)
    assert entry.os.environ["NUCLEUS_HOST"] == "Windows"
    assert entry.os.environ["NUCLEUS_NONINTERACTIVE"] == "1"
    assert seen == [Invocation("apply", ("--user", "admin"), frozenset(), {})]


def test_a_new_checkout_is_written_at_machine_scope(
    tmp_path: Path, monkeypatch, capsys
):
    """A checkout the machine record does not carry is written and broadcast."""
    written: list[str] = []
    broadcast: list[bool] = []
    monkeypatch.setattr(entry, "_machine_repo_root", lambda: r"C:\old")
    monkeypatch.setattr(entry, "_write_machine_repo_root", written.append)
    monkeypatch.setattr(entry, "_clear_user_repo_root", lambda: None)
    monkeypatch.setattr(
        entry, "_broadcast_environment_change", lambda: broadcast.append(True)
    )
    entry._record_machine_repo_root(tmp_path)
    assert written == [str(tmp_path)]


def test_params_json_requires_an_administrator_session(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys
) -> None:
    """The elevated parameter document is refused outside an Administrator session."""
    document = tmp_path / "params.json"
    jsonio.write_atomic(document, {"users": ["admin"]})
    monkeypatch.setattr(entry.privilege, "is_administrator", lambda: False)
    monkeypatch.setattr(
        entry,
        "_converge",
        lambda values: pytest.fail("a non-admin session converged params"),
    )
    monkeypatch.setattr(
        entry, "_relaunch", lambda values: pytest.fail("params re-launched UAC")
    )
    assert entry.main(_invocation("--params-json", str(document))) == 1
    error = capsys.readouterr().err
    assert "Administrator" in error
    assert "require elevation" in error


def test_noninteractive_or_consoleless_relaunch_refuses_clearly(
    monkeypatch: pytest.MonkeyPatch, capsys
) -> None:
    """A strict or windowless session reports UAC unavailability and does not relaunch."""
    monkeypatch.setattr(entry.privilege, "is_administrator", lambda: False)
    monkeypatch.setattr(entry.privilege, "is_interactive", lambda: False)
    monkeypatch.setattr(
        entry, "_relaunch", lambda values: pytest.fail("UAC prompt attempted")
    )
    assert entry.main(_invocation()) == 1
    error = capsys.readouterr().err
    assert "console" in error.casefold() or "noninteractive" in error.casefold()
