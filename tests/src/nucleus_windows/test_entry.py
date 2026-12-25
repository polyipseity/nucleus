"""The Windows apply entry: privilege refusal, UAC re-launch, and Machine scope."""

from pathlib import Path

import pytest

from nucleus import Invocation
from nucleus.core import jsonio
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
    assert options.action == "apply"
    assert options.users == ()
    assert options.config_files == ()
    assert options.switches == frozenset()
    assert options.params_json is None


def test_a_repeated_user_and_config_file_are_all_kept():
    """Both value flags are repeatable, and the order given is the order kept."""
    options = entry._parse(
        ("--user", "first", "--config-file", "system/env.dsc.yml", "--user", "second")
    )
    assert options is not None
    assert options.users == ("first", "second")
    assert options.config_files == ("system/env.dsc.yml",)


def test_every_switch_is_carried_to_the_apply():
    """A no-value flag reaches the convergence as the same flag."""
    options = entry._parse(entry._SWITCHES)
    assert options is not None
    assert options.switches == frozenset(entry._SWITCHES)


def test_a_status_action_carries_the_rest_of_the_command_line():
    """``--action status`` hands its trailing flags to ``nucleus apply status``."""
    options = entry._parse(("--action", "status", "--json"))
    assert options is not None
    assert options.action == "status"
    assert options.remaining == ("--json",)


def test_an_unknown_action_is_refused(capsys):
    """An action the entry does not own is a caller mistake, never an apply."""
    assert entry._parse(("--action", "mystery")) is None
    assert "Unknown action 'mystery'" in capsys.readouterr().err


def test_help_answers_the_usage_text(capsys):
    """``-h`` prints the usage and exits zero without touching the host."""
    assert entry.main(_invocation("-h")) == 0
    out = capsys.readouterr().out
    assert "Usage: nucleus apply" in out
    assert "health-check" not in out
    assert "audit-store" not in out
    assert entry._USAGE == Path(entry.__file__).with_name("apply-usage.txt").read_text(
        encoding="utf-8"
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


def test_the_parameters_round_trip_through_the_document():
    """The document the elevated session reads carries every value it was given."""
    values = entry._Values(
        users=("admin", "guest user"),
        config_files=("system/env.dsc.yml",),
        switches=frozenset({"--no-ai-sync", "--vm-setup"}),
    )
    document = entry._document(values)
    assert document["no_ai_sync"] is True
    assert document["replica_sync"] is False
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
        entry._Values(users=("guest user",), switches=frozenset({"--vm-setup"}))
    )
    assert arguments == ("--user", "guest user", "--vm-setup")


def test_the_cancelled_prompt_reports_and_removes_the_document(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys
):
    """A re-launch that never started is an error, and leaves no parameters behind."""
    document = tmp_path / "params.json"
    document.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(entry, "_write_params", lambda values: document)
    monkeypatch.setattr(entry, "_elevate", lambda parameters: None)
    assert entry._relaunch(entry._Values()) == 1
    assert "cancelled the elevation prompt" in capsys.readouterr().err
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
    monkeypatch.setattr(entry, "_is_administrator", lambda: False)
    seen: list[entry._Values] = []
    monkeypatch.setattr(entry, "_relaunch", lambda values: seen.append(values) or 5)
    assert entry.main(_invocation("--user", "admin", "--replica-sync")) == 5
    assert seen == [
        entry._Values(users=("admin",), switches=frozenset({"--replica-sync"}))
    ]


def test_an_already_elevated_session_is_refused(
    monkeypatch: pytest.MonkeyPatch, capsys
):
    """An elevated apply is refused before any state change, not re-launched."""
    monkeypatch.setattr(entry, "_is_administrator", lambda: True)
    monkeypatch.setattr(
        entry, "_relaunch", lambda values: pytest.fail("an elevated session relaunched")
    )
    assert entry.main(_invocation()) == 1
    assert "must not be run as Administrator" in capsys.readouterr().err


@pytest.mark.parametrize("action", ["health-check", "audit-store"])
def test_removed_actions_are_refused(action, capsys):
    """The Windows entry has no health or store action, so it refuses both."""
    assert entry.main(_invocation("--action", action)) == 2
    assert (
        f"Unknown action '{action}'. Valid actions: apply, status."
        in capsys.readouterr().err
    )


def test_status_hands_over_to_the_apply_command(monkeypatch: pytest.MonkeyPatch):
    """Status stays the Python command's, with its own flags forwarded."""
    seen: list[Invocation] = []
    monkeypatch.setattr(
        entry, "nucleus_apply_main", lambda invocation: seen.append(invocation) or 0
    )
    assert entry.main(_invocation("--action", "status", "--json")) == 0
    assert seen == [Invocation("status", ("status", "--json"), frozenset(), {})]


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
    assert entry._converge(entry._Values(users=("admin",))) == 0
    assert recorded == [tmp_path]
    assert entry.os.environ["NUCLEUS_REPO_ROOT"] == str(tmp_path)
    assert entry.os.environ["NUCLEUS_HOST"] == "Windows"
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
    assert broadcast == [True]
    assert (
        f"set NUCLEUS_REPO_ROOT={tmp_path} (Machine scope)" in capsys.readouterr().out
    )


def test_a_checkout_the_machine_already_carries_is_left_alone(
    tmp_path: Path, monkeypatch
):
    """A matching record writes nothing, so a repeated apply has no registry effect."""
    monkeypatch.setattr(entry, "_machine_repo_root", lambda: str(tmp_path))
    monkeypatch.setattr(
        entry,
        "_write_machine_repo_root",
        lambda value: pytest.fail("the machine record was rewritten"),
    )
    monkeypatch.setattr(
        entry,
        "_broadcast_environment_change",
        lambda: pytest.fail("the environment was broadcast unchanged"),
    )
    entry._record_machine_repo_root(tmp_path)


def test_the_relaunch_names_this_entry_and_its_document(tmp_path: Path):
    """The re-launch runs the checkout's entry, so the elevated session is this command."""
    document = tmp_path / "params.json"
    parameters = entry._relaunch_parameters(document)
    assert "nucleus_windows.entry" in parameters
    assert str(document) in parameters
    assert "--params-json" in parameters


def test_the_document_type_is_what_the_writer_names():
    """The document type and the reader's keys agree, so a rename breaks one test."""
    assert set(entry._document(entry._Values())) == {
        "users",
        "config_files",
        *(flag.removeprefix("--").replace("-", "_") for flag in entry._SWITCHES),
    }
