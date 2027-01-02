"""The Windows apply's command line, preflight, and pinning names."""

import io
import os
import re
from collections.abc import Mapping
from pathlib import Path
from typing import cast

import pytest

from nucleus import Invocation
from nucleus.core import cli as core_cli
from nucleus.core import frames, logs_settings, process, stream, sudo
from nucleus.core.identity import Identity
from nucleus.core.jsonio import JSON
from nucleus.core.progress import Progress
from nucleus.dsc import apply as dsc_apply
from nucleus.dsc import document as dsc_document
from nucleus_apply import console, runlog, stages
from nucleus_windows import apply as apply_module
from nucleus_windows import user_registry

"""Public API of this module."""
__all__: tuple[str, ...] = ()


@pytest.fixture(autouse=True)
def _local_log_dir(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Keep every Windows apply run log and environment toggle inside the test."""
    monkeypatch.setattr(
        apply_module.runlog.env, "log_dir", lambda _root: tmp_path / "logs"
    )
    monkeypatch.setenv(sudo.NONINTERACTIVE_ENV, "0")


"""The checkout root, three levels above this test module."""
_ROOT = Path(__file__).resolve().parents[3]

"""The DSC files that register Windows scheduled tasks, both using the root token."""
_SCHEDULER_DOCUMENTS = (
    "system/scheduler.dsc.yml",
    "system/scheduler-user.dsc.yml",
)

"""A minimal DSC document whose task action carries the root token in a literal."""
_ROOT_TOKEN_DOCUMENT = """\
$schema: https://aka.ms/dsc/schemas/v3/bundled/config/document.json
resources:
  - name: testTask
    type: Microsoft.Windows/WindowsPowerShell
    properties:
      resources:
        - name: testTaskResource
          type: Microsoft.Windows.Settings/TaskScheduler
          properties:
            TaskPath: \\nucleus\\
            TaskName: test
            Action: |
              $RepoRoot = '__NUCLEUS_REPO_ROOT__'
            Trigger: Daily
"""

"""A checkout root carrying an apostrophe and a space."""
_APOSTROPHE_ROOT = r"C:\Users\O'Brien\My Repo"

"""A primary-user root carrying an apostrophe."""
_APOSTROPHE_USER_ROOT = r"C:\Users\O'Brien\AppData\Local\nucleus"

"""A concrete primary-user root for scheduler assertions."""
_PRIMARY_USER_ROOT = r"C:\Users\Primary\AppData\Local\nucleus"


def test_no_arguments_select_every_default():
    """An apply with no options converges the default DSC set for the session user."""
    options = apply_module._options(())
    assert options is not None
    assert options.users == ()
    assert options.config_files == apply_module._DEFAULT_CONFIG_FILES
    assert options.secrets
    assert options.user_state
    assert options.system


def test_a_repeated_user_and_config_file_are_all_kept():
    """Both value flags are repeatable, and the order given is the order kept."""
    options = apply_module._options(
        ("--user", "first", "--config-file", "system/env.dsc.yml", "--user", "second")
    )
    assert options is not None
    assert options.users == ("first", "second")
    assert options.config_files == ("system/env.dsc.yml",)


def test_optional_parity_turns_off_all_three_groups():
    """The umbrella switch clears secrets, user-state, and system together."""
    options = apply_module._options(("--no-optional-parity",))
    assert options is not None
    assert not options.secrets
    assert not options.user_state
    assert not options.system


def test_a_narrow_switch_leaves_the_other_groups_on():
    """Each group's own switch touches only that group."""
    options = apply_module._options(("--no-secrets-parity",))
    assert options is not None
    assert not options.secrets
    assert options.user_state
    assert options.system


def test_a_value_flag_without_a_value_is_refused():
    """A dangling flag is a usage error, not an empty username."""
    assert apply_module._options(("--user",)) is None


def test_an_unknown_argument_is_refused():
    """An argument this command does not own never reaches a step."""
    assert apply_module._options(("--mystery",)) is None


def test_a_usage_error_exits_two():
    """A refused command line reports the usage status, not a convergence one."""
    assert apply_module.main(Invocation("apply", ("--mystery",), frozenset(), {})) == 2


def test_a_malformed_user_record_stops_the_preflight():
    """A registry record with no home directory is reported as an apply error."""
    options = apply_module._options(())
    assert options is not None
    document: Mapping[str, JSON] = {"users": [{"name": "admin"}]}
    with pytest.raises(apply_module._ApplyError, match="no home directory"):
        apply_module._preflight(document, options)


def test_a_user_file_outside_the_user_directory_stops_the_preflight(
    monkeypatch: pytest.MonkeyPatch,
):
    """A registry file entry with a separator is reported as an apply error."""
    monkeypatch.setattr(apply_module.getpass, "getuser", lambda: "admin")
    options = apply_module._options(())
    assert options is not None
    document: Mapping[str, JSON] = {
        "users": [
            {
                "name": "admin",
                "homeDirectory": "C:/Users/admin",
                "dscConfigFiles": ["../escape.dsc.yml"],
            }
        ],
        "primaryUser": {"name": "admin", "homeDirectory": "C:/Users/admin"},
    }
    with pytest.raises(apply_module._ApplyError, match="path separators"):
        apply_module._preflight(document, options)


@pytest.mark.parametrize(
    "error_type",
    (apply_module.executable.ExecutableError, apply_module.tooling.ToolingError),
)
def test_an_executable_resolution_failure_is_an_apply_error(
    error_type, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """A missing executable or its environment error stops the apply cleanly."""
    monkeypatch.setenv("PROGRAMDATA", str(tmp_path / "ProgramData"))

    def unresolved(_environ: Mapping[str, str]) -> str:
        """Raise the configured resolver error."""
        raise error_type("Unable to resolve managed executable path for 'sops'.")

    monkeypatch.setattr(apply_module.executable, "sops", unresolved)
    with pytest.raises(apply_module._ApplyError, match="'sops'"):
        apply_module._paths(tmp_path, {"primaryUser": None})


def test_every_pinned_copy_lands_under_the_generated_directory():
    """The pinned names and the remapped names agree, so WinGet finds each file."""
    paths = apply_module._Paths(
        repo_root=Path("/repo"),
        config_dir=Path("/repo/src/nucleus_windows/host"),
        secrets_dir=Path("/repo/src/secrets"),
        machine_ssh_key=Path("/ProgramData/ssh/ssh_host_ed25519_key"),
        primary_ssh_key=Path(),
        sops="sops",
        gpg="gpg",
        ssh_keygen="ssh-keygen",
        prek="",
    )
    for name in (*apply_module._LOCKED_CONFIG_FILES, apply_module._PACKAGES_CONFIG):
        written = apply_module._locked_path(paths, name)
        applied = apply_module._remapped((name,))
        assert str(written) == str(paths.config_dir / applied[0])


def test_an_unpinned_document_keeps_its_name():
    """A DSC file the lockfile does not pin is applied where it lives."""
    assert apply_module._remapped(("system/env.dsc.yml",)) == ("system/env.dsc.yml",)


@pytest.mark.parametrize("value,expected", [(True, "true"), (False, "false")])
def test_parity_switches_reach_a_step_as_lowercase_booleans(value, expected):
    """Every step reads parity switches as lowercase boolean strings."""
    assert apply_module._enabled(value) == expected


def test_an_unset_environment_variable_is_refused(monkeypatch):
    """A step that needs a variable may not be handed an invented value."""
    monkeypatch.delenv("PROGRAMDATA", raising=False)
    with pytest.raises(apply_module._ApplyError, match="PROGRAMDATA is unset"):
        apply_module._environment("PROGRAMDATA")


def test_a_step_that_fails_stops_the_apply(monkeypatch):
    """A non-zero step is an error naming the step, never a warning."""
    monkeypatch.setattr(apply_module.service_entries, "run", lambda argv, **kwargs: 3)
    with pytest.raises(apply_module._ApplyError, match="caddy failed with status 3"):
        apply_module._service("caddy", "--enabled", "true")


def test_a_returning_step_does_not_stop_the_apply(monkeypatch):
    """A zero status is the only signal the apply needs to continue."""
    monkeypatch.setattr(apply_module.service_entries, "run", lambda argv, **kwargs: 0)
    apply_module._service("caddy", "--enabled", "true")


def test_the_pins_are_exactly_the_documents_the_lockfile_covers():
    """A new pinned document is one entry, not a second copy of the list."""
    assert set(apply_module._LOCKED_CONFIG_FILES) <= set(
        apply_module._DEFAULT_CONFIG_FILES
    )
    assert apply_module._PACKAGES_CONFIG in apply_module._DEFAULT_CONFIG_FILES
    assert apply_module._PACKAGES_CONFIG not in apply_module._LOCKED_CONFIG_FILES


def _paths_at(root: Path) -> apply_module._Paths:
    """Return the paths record rooted at ``root``, with no executables."""
    return apply_module._Paths(
        repo_root=root,
        config_dir=root / "config",
        secrets_dir=root / "secrets",
        machine_ssh_key=root / "ssh_host_ed25519_key",
        primary_ssh_key=Path(),
        sops="sops",
        gpg="gpg",
        ssh_keygen="ssh-keygen",
        prek="",
    )


def test_wallpapers_reports_a_malformed_decrypted_document(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A decrypted wallpaper with no string data becomes an _ApplyError."""
    user = tmp_path.name
    repo = tmp_path / "repo"
    overlay = repo / "src" / "users" / user / "wallpapers"
    (overlay / "encrypted").mkdir(parents=True)
    (overlay / "encrypted" / "a.png.sops").write_text("blob")
    (overlay / "wallpapers").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(apply_module.getpass, "getuser", lambda: user)
    monkeypatch.setattr(
        apply_module.service_entries,
        "decrypted",
        lambda *_args, **_kwargs: {"data": 1},
    )
    record = user_registry.UserRecord(name=user, home=tmp_path)
    with pytest.raises(apply_module._ApplyError, match="carries no data"):
        apply_module._wallpapers(_paths_at(repo), (record,))


def test_wallpapers_decrypts_through_the_shared_plaintext_helper(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The apply hands each blob to the shared plaintext helper."""
    user = tmp_path.name
    repo = tmp_path / "repo"
    overlay = repo / "src" / "users" / user / "wallpapers"
    (overlay / "encrypted").mkdir(parents=True)
    (overlay / "encrypted" / "a.png.sops").write_text("blob")
    (overlay / "wallpapers").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(apply_module.getpass, "getuser", lambda: user)
    seen: list[Path] = []

    def plaintext(blob: Path, *, decrypt: object) -> bytes:
        """Record the blob and answer bytes without running the chain."""
        del decrypt
        seen.append(blob)
        return b"pixels"

    monkeypatch.setattr(apply_module.wallpapers, "plaintext", plaintext)
    record = user_registry.UserRecord(name=user, home=tmp_path)
    deployed = apply_module._wallpapers(_paths_at(repo), (record,))
    assert deployed == str(tmp_path / "Pictures" / "wallpapers" / "a.png")
    assert seen == [overlay / "encrypted" / "a.png.sops"]


def _scheduler_actions(loaded: dsc_document.DscDocument) -> tuple[str, ...]:
    """Return every TaskScheduler ``Action`` carried by a loaded document."""
    actions: list[str] = []
    for resource in loaded.resources:
        nested = resource.properties.get("resources")
        if not isinstance(nested, list):
            continue
        for raw in cast("list[JSON]", nested):
            item = cast("Mapping[str, JSON]", raw)
            properties = item.get("properties")
            if not isinstance(properties, Mapping):
                continue
            action = cast("Mapping[str, JSON]", properties).get("Action")
            if isinstance(action, str):
                actions.append(action)
    return tuple(actions)


def _scheduler_tasks(loaded: dsc_document.DscDocument) -> dict[str, str]:
    """Return each TaskScheduler ``Action`` keyed by its ``TaskName``."""
    tasks: dict[str, str] = {}
    for resource in loaded.resources:
        nested = resource.properties.get("resources")
        if not isinstance(nested, list):
            continue
        for raw in cast("list[JSON]", nested):
            item = cast("Mapping[str, JSON]", raw)
            properties = item.get("properties")
            if not isinstance(properties, Mapping):
                continue
            fields = cast("Mapping[str, JSON]", properties)
            name = fields.get("TaskName")
            action = fields.get("Action")
            if isinstance(name, str) and isinstance(action, str):
                tasks[name] = action
    return tasks


def test_every_scheduled_task_embeds_the_checkout_root(tmp_path: Path) -> None:
    """The applied scheduler documents carry the concrete root, not the env var."""
    host = _ROOT / "src" / "nucleus_windows" / "host"
    repo_root = r"C:\Users\test\repo"
    for name in _SCHEDULER_DOCUMENTS:
        source = host / name
        resolved = dsc_apply.apply_configuration(
            source,
            repo_root=repo_root,
            user_root=_PRIMARY_USER_ROOT,
            temp_dir=tmp_path,
            run=False,
        )
        assert resolved != source, name
        text = resolved.read_text()
        assert dsc_apply.REPO_ROOT_TOKEN not in text, name
        assert dsc_apply.USER_ROOT_TOKEN not in text, name
        actions = _scheduler_actions(dsc_document.load(resolved))
        assert actions, name
        for action in actions:
            assert "$env:NUCLEUS_REPO_ROOT" not in action, name
            assert "NUCLEUS_REPO_ROOT not set" not in action, name
            if "python-handover.ps1" in action:
                assert f"$RepoRoot = '{repo_root}'" in action, name


def test_scheduler_watchdog_sets_primary_user_root_before_handover(
    tmp_path: Path,
) -> None:
    """The SYSTEM watchdog exports the primary-user root before Python handover."""
    source = _ROOT / "src" / "nucleus_windows" / "host" / "system" / "scheduler.dsc.yml"
    resolved = dsc_apply.apply_configuration(
        source,
        repo_root=r"C:\repo",
        user_root=_PRIMARY_USER_ROOT,
        temp_dir=tmp_path,
        run=False,
    )
    actions = _scheduler_actions(dsc_document.load(resolved))
    watchdog = next(
        action
        for action in actions
        if "nucleus_windows.service_entries" in action and "'watchdog'" in action
    )
    env_line = f"$env:NUCLEUS_USER_ROOT = '{_PRIMARY_USER_ROOT}'"
    assert env_line in watchdog
    assert dsc_apply.USER_ROOT_TOKEN not in watchdog
    assert watchdog.index(env_line) < watchdog.index("Invoke-NucleusPythonHandover")


def test_every_scheduler_handover_sets_strict_mode(tmp_path: Path) -> None:
    """Every Windows scheduled Python handover runs in strict mode."""
    source = _ROOT / "src" / "nucleus_windows" / "host" / "system" / "scheduler.dsc.yml"
    resolved = dsc_apply.apply_configuration(
        source,
        repo_root=r"C:\repo",
        user_root=_PRIMARY_USER_ROOT,
        temp_dir=tmp_path,
        run=False,
    )
    actions = _scheduler_actions(dsc_document.load(resolved))
    env_line = "$env:NUCLEUS_NONINTERACTIVE = '1'"
    assert actions
    for action in actions:
        assert "Invoke-NucleusPythonHandover" in action
        assert env_line in action
        assert action.index(env_line) < action.index("Invoke-NucleusPythonHandover")


def test_weekly_gc_task_disables_every_daily_owned_slice(tmp_path: Path) -> None:
    """The Windows weekly sweep leaves the daily-owned GC slices to their tasks."""
    source = _ROOT / "src" / "nucleus_windows" / "host" / "system" / "scheduler.dsc.yml"
    resolved = dsc_apply.apply_configuration(
        source,
        repo_root=r"C:\repo",
        user_root=_PRIMARY_USER_ROOT,
        temp_dir=tmp_path,
        run=False,
    )
    weekly = _scheduler_tasks(dsc_document.load(resolved))["gc-weekly"]
    assert "Invoke-NucleusPythonHandover -Command 'gc'" in weekly
    arguments = re.search(r"-Arguments @\(([^)]*)\)", weekly)
    assert arguments is not None
    flags = set(re.findall(r"'([^']+)'", arguments.group(1)))
    assert flags == {
        "--no-system-gc",
        "--no-nix-gc",
        "--no-log-gc",
        "--no-sccache-gc",
    }


def test_nested_powershell_commands_escape_their_literals(tmp_path: Path) -> None:
    """Nested pwsh -Command strings wrap only escaped values in single quotes."""
    host = _ROOT / "src" / "nucleus_windows" / "host"
    escaped_root = _APOSTROPHE_ROOT.replace("'", "''")
    escaped_user_root = _APOSTROPHE_USER_ROOT.replace("'", "''")
    for name in _SCHEDULER_DOCUMENTS:
        resolved = dsc_apply.apply_configuration(
            host / name,
            repo_root=_APOSTROPHE_ROOT,
            user_root=_APOSTROPHE_USER_ROOT,
            temp_dir=tmp_path,
            run=False,
        )
        actions = _scheduler_actions(dsc_document.load(resolved))
        assert actions, name
        for action in actions:
            assert _APOSTROPHE_ROOT not in action, name
            if "python-handover.ps1" in action:
                assert f"$RepoRoot = '{escaped_root}'" in action, name
            if "$env:NUCLEUS_USER_ROOT" in action:
                assert f"$env:NUCLEUS_USER_ROOT = '{escaped_user_root}'" in action, name
            escaped = set(
                re.findall('\\$(\\w+) = \\$[\\w.]+ -replace "\'", "\'\'"', action)
            )
            for line in action.splitlines():
                if '-Command "' not in line:
                    continue
                nested = line.split('-Command "', 1)[1].rsplit('"', 1)[0]
                interpolated = re.findall("'\\$(\\w+)'", nested)
                assert interpolated, line
                for variable in interpolated:
                    assert variable in escaped, line


def test_the_root_token_becomes_one_escaped_powershell_literal(
    tmp_path: Path,
) -> None:
    """A checkout path containing an apostrophe stays a valid single-quoted string."""
    config = tmp_path / "task.dsc.yml"
    config.write_text(_ROOT_TOKEN_DOCUMENT)
    resolved = dsc_apply.apply_configuration(
        config,
        repo_root=r"C:\Users\O'Brien\repo",
        temp_dir=tmp_path,
        run=False,
    )
    assert "$RepoRoot = 'C:\\Users\\O''Brien\\repo'" in resolved.read_text()


def test_a_root_token_without_a_root_is_an_error(tmp_path: Path) -> None:
    """The token is never silently substituted with an empty string."""
    config = tmp_path / "task.dsc.yml"
    config.write_text(_ROOT_TOKEN_DOCUMENT)
    with pytest.raises(dsc_apply.ApplyError, match="no repository root"):
        dsc_apply.apply_configuration(config, temp_dir=tmp_path, run=False)


def test_windows_apply_resets_user_then_system_health_explicitly(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Elevated deployment clears the USER store then the SYSTEM store, once each."""
    monkeypatch.setenv("PROGRAMDATA", str(tmp_path / "ProgramData"))
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "profile"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    monkeypatch.setattr(apply_module.getpass, "getuser", lambda: "admin")
    calls: list[tuple[str, ...]] = []

    def record(service: str, *arguments: str, **_options: object) -> None:
        """Record one service step invocation."""
        calls.append((service, *arguments))

    monkeypatch.setattr(apply_module, "_service", record)
    options = apply_module._options(("--no-optional-parity",))
    assert options is not None
    record_user = user_registry.UserRecord(name="admin", home=tmp_path)
    apply_module._services(
        _paths_at(_ROOT), options, (record_user,), (), report=None, stage="apply"
    )
    health = [call for call in calls if call[0] == "service-health"]
    assert health == [
        ("service-health", "--scope", "user"),
        ("service-health", "--scope", "system"),
    ]


def test_preflight_checks_the_windows_system_drive_space(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The preflight reads the policy and checks the Windows system drive."""
    monkeypatch.setattr(apply_module.getpass, "getuser", lambda: "admin")
    seen: list[int] = []
    monkeypatch.setattr(
        apply_module.config_deploy,
        "config_files",
        lambda records, wanted, options: (),
    )
    monkeypatch.setattr(
        apply_module.windows_space,
        "check_system_drive",
        lambda minimum, **kwargs: seen.append(minimum),
    )
    options = apply_module._options(())
    assert options is not None
    document: Mapping[str, JSON] = {
        "users": [
            {
                "name": "admin",
                "homeDirectory": "C:/Users/admin",
            }
        ],
        "primaryUser": {"name": "admin", "homeDirectory": "C:/Users/admin"},
    }
    apply_module._preflight(document, options)
    assert seen == [apply_module.space.load().min_free_bytes]


def test_preflight_zero_min_free_skips_the_windows_space_probe(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """`--min-free-bytes 0` changes nothing and emits the shared health notice."""
    monkeypatch.setattr(apply_module.getpass, "getuser", lambda: "admin")
    monkeypatch.setattr(
        apply_module.config_deploy,
        "config_files",
        lambda records, wanted, options: (),
    )
    monkeypatch.setattr(
        apply_module.windows_space,
        "system_drive_free_bytes",
        lambda *args, **kwargs: pytest.fail("zero threshold must not probe"),
    )
    monkeypatch.delenv("SystemDrive", raising=False)
    options = apply_module._options(("--min-free-bytes", "0"))
    assert options is not None
    document: Mapping[str, JSON] = {
        "users": [{"name": "admin", "homeDirectory": "C:/Users/admin"}],
        "primaryUser": {"name": "admin", "homeDirectory": "C:/Users/admin"},
    }
    apply_module._preflight(document, options)
    assert (
        "health: disk space check disabled by --min-free-bytes 0\n"
        in capsys.readouterr().out
    )


@pytest.mark.parametrize(
    "error_type",
    (apply_module.space.SpaceError, apply_module.windows_space.SpaceCheckError),
)
def test_preflight_reports_system_drive_space_errors_as_apply_errors(
    error_type: type[Exception], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Space policy and system-drive failures stop preflight as apply errors."""
    monkeypatch.setattr(apply_module.getpass, "getuser", lambda: "admin")
    monkeypatch.setattr(
        apply_module.config_deploy,
        "config_files",
        lambda records, wanted, options: (),
    )

    def fail(_minimum: int, **_kwargs: object) -> None:
        """Raise the configured space error."""
        raise error_type("disk space unavailable")

    monkeypatch.setattr(apply_module.windows_space, "check_system_drive", fail)
    options = apply_module._options(())
    assert options is not None
    document: Mapping[str, JSON] = {
        "users": [
            {
                "name": "admin",
                "homeDirectory": "C:/Users/admin",
            }
        ],
        "primaryUser": {"name": "admin", "homeDirectory": "C:/Users/admin"},
    }
    with pytest.raises(apply_module._ApplyError, match="disk space unavailable"):
        apply_module._preflight(document, options)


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
def test_pre_command_options_reach_the_real_windows_apply_handler(
    prefix: tuple[tuple[str, core_cli.OptionValue], ...],
    field: str,
    expected: object,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Pre-command options reach the real Windows apply handler's parsed options."""
    root = tmp_path / "repo"
    root.mkdir()
    monkeypatch.setattr(apply_module.log_management, "repo_root", lambda: root)
    seen: list[apply_module._Options] = []

    def capture(
        options: apply_module._Options,
        *,
        log: object = None,
        state: object = None,
    ) -> int:
        """Record the options instead of converging the host."""
        del log, state
        seen.append(options)
        return 0

    monkeypatch.setattr(apply_module, "_apply", capture)
    invocation = Invocation("apply", (), frozenset(), {}, prefix=prefix)
    assert apply_module.main(invocation) == 0
    assert len(seen) == 1
    assert getattr(seen[0], field) == expected


def test_help_prints_the_usage_and_exits_zero(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """``-h`` and ``--help`` print the Windows apply usage text without applying."""
    assert apply_module.main(Invocation("apply", ("--help",), frozenset(), {})) == 0
    out = capsys.readouterr().out
    assert out == core_cli.render_help(apply_module.COMMAND_SPEC)
    assert "--verbose" in out and "[<PHASE[,PHASE...]>]..." in out
    assert "Stream child lines live; --verbose alone selects all phases." in out


def test_unknown_argument_reports_a_usage_error_and_usage_text(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """An undeclared token exits 2 with one F1 error and the usage text."""
    assert apply_module.main(Invocation("apply", ("--mystery",), frozenset(), {})) == 2
    err = capsys.readouterr().err
    assert "apply: error: unknown option '--mystery'" in err
    assert "usage: nucleus apply" in err


def test_verbose_and_min_free_options_parse() -> None:
    """The Windows apply accepts --verbose, its stage list, and --min-free-bytes."""
    options = apply_module._options(("--verbose", "--min-free-bytes", "007"))
    assert options is not None
    assert options.verbose == ("pre-apply", "apply", "post-apply", "manual")
    assert options.min_free_bytes == "7"
    selected = apply_module._options(("--verbose=pre-apply,apply",))
    assert selected is not None
    assert selected.verbose == ("pre-apply", "apply")


def test_windows_apply_publishes_the_four_phases_in_order() -> None:
    """The Windows phases are pre-apply, apply, post-apply, and manual."""
    assert apply_module._STAGES == ("pre-apply", "apply", "post-apply", "manual")
    record = apply_module._History(Path("/repo"), "admin")
    assert record.phase == "pre-apply"


@pytest.mark.parametrize(
    "arguments",
    (
        ("--verbose", "--verbose=pre-apply"),
        ("--verbose=pre-apply", "--verbose"),
    ),
)
def test_mixed_bare_and_valued_verbose_keeps_all_stages(
    arguments: tuple[str, ...],
) -> None:
    """A bare --verbose mixed with a stage value still selects every stage."""
    options = apply_module._options(arguments)
    assert options is not None
    assert options.verbose == ("pre-apply", "apply", "post-apply", "manual")


@pytest.mark.parametrize("value", ("", " ", "pre-apply,unknown", "unknown,unknown"))
def test_invalid_verbose_stage_is_refused_with_valid_stages(
    value: str, capsys: pytest.CaptureFixture[str]
) -> None:
    """An invalid --verbose value is a usage error listing the valid phases."""
    assert (
        apply_module.main(Invocation("apply", (f"--verbose={value}",), frozenset(), {}))
        == 2
    )
    err = capsys.readouterr().err
    assert "valid phases: pre-apply, apply, post-apply, manual" in err
    assert "usage: nucleus apply" in err


def test_a_windows_manual_failure_does_not_mask_a_post_apply_failure(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A manual exception yields to the recorded post-apply failure and stage."""
    post_apply_entry = apply_module._post_apply
    _failure_phases(monkeypatch, tmp_path, services=lambda *_a, **_k: None)
    monkeypatch.setattr(apply_module, "_post_apply", post_apply_entry)
    monkeypatch.setattr(apply_module.service_entries, "run", lambda *_a, **_k: 1)

    def fail_manual(*_args: object, **_options: object) -> None:
        """Fail the manual print the way an unreadable manual does."""
        raise OSError(5, "manual unavailable")

    monkeypatch.setattr(apply_module.post_apply, "manual", fail_manual)
    monkeypatch.delenv(sudo.NONINTERACTIVE_ENV, raising=False)
    assert (
        apply_module.main(
            Invocation("apply", ("--verbose=post-apply",), frozenset(), {})
        )
        == 1
    )
    captured = capsys.readouterr()
    log = next((tmp_path / "logs").glob("apply-*.log"))
    assert f"apply: error: post-apply failed, log: {log}" in captured.err
    assert "manual unavailable" not in captured.err


def test_a_windows_manual_only_failure_names_the_manual_phase(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A manual failure after a successful post-apply reports the manual phase."""
    _failure_phases(monkeypatch, tmp_path, services=lambda *_a, **_k: None)

    def fail_manual(*_args: object, **_options: object) -> None:
        """Fail the manual print the way an unreadable manual does."""
        raise OSError(5, "manual unavailable")

    monkeypatch.setattr(apply_module.post_apply, "manual", fail_manual)
    monkeypatch.delenv(sudo.NONINTERACTIVE_ENV, raising=False)
    assert (
        apply_module.main(Invocation("apply", ("--verbose=manual",), frozenset(), {}))
        == 1
    )
    captured = capsys.readouterr()
    log = next((tmp_path / "logs").glob("apply-*.log"))
    assert (
        f"apply: error: manual: manual-steps: OSError: [Errno 5] manual unavailable, "
        f"log: {log}"
    ) in captured.err
    assert "apply: error: post-apply" not in captured.err


def test_a_windows_manual_interrupt_outranks_a_post_apply_failure(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """An interrupt during the manual phase propagates despite a post-apply failure."""
    post_apply_entry = apply_module._post_apply
    _failure_phases(monkeypatch, tmp_path, services=lambda *_a, **_k: None)
    monkeypatch.setattr(apply_module, "_post_apply", post_apply_entry)
    monkeypatch.setattr(apply_module.service_entries, "run", lambda *_a, **_k: 1)

    def interrupt_manual(*_args: object, **_options: object) -> None:
        """Interrupt the manual print the way an operator Ctrl-C does."""
        raise KeyboardInterrupt

    monkeypatch.setattr(apply_module.post_apply, "manual", interrupt_manual)
    monkeypatch.delenv(sudo.NONINTERACTIVE_ENV, raising=False)
    with pytest.raises(KeyboardInterrupt):
        apply_module.main(
            Invocation("apply", ("--verbose=post-apply",), frozenset(), {})
        )
    assert "apply: error: post-apply failed" not in capsys.readouterr().err


def test_the_windows_manual_phase_runs_one_manual_step(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The manual phase prints the Windows manual through one manual steps step."""
    _failure_phases(monkeypatch, tmp_path, services=lambda *_a, **_k: None)
    manual = tmp_path / "repo" / "src" / "nucleus_windows" / "host" / "MANUAL.md"
    manual.parent.mkdir(parents=True)
    manual.write_text("windows manual body\n", encoding="utf-8")
    entered: list[str] = []
    original = frames.Step.__init__

    def record(
        self: frames.Step,
        identity: Identity,
        progress: Progress | None = None,
        *,
        suppress: bool = False,
    ) -> None:
        """Record each step identity the frames enter."""
        entered.append(identity.id)
        original(self, identity, progress, suppress=suppress)

    monkeypatch.setattr(frames.Step, "__init__", record)
    assert apply_module.main(Invocation("apply", (), frozenset(), {})) == 0
    assert entered == [stages.MANUAL_STEPS.id]
    out = capsys.readouterr().out
    rule = f"{'━' * 36} manual {'━' * 36}"
    assert out.index(f"{rule}\n") < out.index("manual: reading the host manual")
    assert out.index("manual: reading the host manual") < out.index(
        "windows manual body"
    )
    assert out.index("windows manual body") < out.index("✓ manual steps done in ")
    assert out.index("✓ manual steps done in ") < out.index("✓ manual done in ")
    assert out.rstrip().endswith("apply: done")


def test_a_failed_windows_post_apply_still_runs_the_manual_and_summarizes(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A failed post-apply still closes before manual and keeps the failure summary."""
    post_apply_entry = apply_module._post_apply
    _failure_phases(monkeypatch, tmp_path, services=lambda *_a, **_k: None)
    monkeypatch.setattr(apply_module, "_post_apply", post_apply_entry)
    monkeypatch.setattr(apply_module.service_entries, "run", lambda *_a, **_k: 1)
    monkeypatch.delenv(sudo.NONINTERACTIVE_ENV, raising=False)
    assert (
        apply_module.main(
            Invocation("apply", ("--verbose=post-apply",), frozenset(), {})
        )
        == 1
    )
    captured = capsys.readouterr()
    log = next((tmp_path / "logs").glob("apply-*.log"))
    assert f"apply: error: post-apply failed, log: {log}" in captured.err
    assert captured.out.index("✓ manual steps done in ") < captured.out.index(
        "✓ manual done in "
    )
    assert "apply: done" not in captured.out


def test_apply_threads_one_report_and_phase_stage_into_every_step(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every Windows apply phase receives the same non-None report and its stage."""
    options = apply_module._options(("--verbose=apply",))
    assert options is not None
    root = tmp_path / "repo"
    root.mkdir()
    paths = _paths_at(root)
    calls: list[tuple[str, stream.Report | None, str]] = []

    def record(name: str, result: object = None):
        """Return a step stub that records its report and stage."""

        def step(*_args: object, **kwargs: object) -> object:
            """Record one report-bearing call and return the fixed result."""
            report = cast(stream.Report | None, kwargs["report"])
            stage = cast(str, kwargs["stage"])
            calls.append((name, report, stage))
            return result

        return step

    monkeypatch.setattr(apply_module.log_management, "repo_root", lambda: root)
    monkeypatch.setattr(apply_module.user_registry, "assemble", lambda _root: {})
    monkeypatch.setattr(apply_module, "_paths", lambda root, document: paths)
    monkeypatch.setattr(apply_module.getpass, "getuser", lambda: "admin")
    monkeypatch.setattr(apply_module.history, "record", lambda *a, **kw: None)
    monkeypatch.setattr(apply_module, "_preflight", record("preflight", ((), ())))
    monkeypatch.setattr(apply_module, "_identity", record("identity"))
    monkeypatch.setattr(apply_module, "_wallpapers", record("wallpapers", "wall.png"))
    monkeypatch.setattr(apply_module, "_dsc", record("dsc", ()))
    monkeypatch.setattr(apply_module, "_toolchains", record("toolchains"))
    monkeypatch.setattr(apply_module, "_user_surfaces", record("user-surfaces"))
    monkeypatch.setattr(apply_module, "_services", record("services"))
    monkeypatch.setattr(apply_module, "_post_apply", record("post-apply"))
    log = runlog.RunLog(tmp_path / "apply.log", io.StringIO(), io.StringIO())
    monkeypatch.delenv(sudo.NONINTERACTIVE_ENV, raising=False)
    apply_module._apply(options, log=log)
    assert os.environ["NUCLEUS_NONINTERACTIVE"] == "1"
    assert [name for name, _report, _stage in calls] == [
        "preflight",
        "identity",
        "wallpapers",
        "dsc",
        "toolchains",
        "user-surfaces",
        "services",
        "post-apply",
    ]
    reports = [report for _name, report, _stage in calls]
    assert all(report is not None for report in reports)
    assert len({id(report) for report in reports}) == 1
    assert reports[0] is not None and reports[0].shows("apply")
    assert [(name, stage) for name, _report, stage in calls] == [
        ("preflight", "pre-apply"),
        ("identity", "pre-apply"),
        ("wallpapers", "pre-apply"),
        ("dsc", "apply"),
        ("toolchains", "apply"),
        ("user-surfaces", "apply"),
        ("services", "apply"),
        ("post-apply", "post-apply"),
    ]


def test_a_converging_windows_apply_closes_with_done(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A successful Windows apply ends with the closing done line."""
    _failure_phases(monkeypatch, tmp_path, services=lambda *_a, **_k: None)
    assert apply_module.main(Invocation("apply", (), frozenset(), {})) == 0
    out = capsys.readouterr().out
    assert out.rstrip().endswith("apply: done")


def test_a_failed_windows_apply_prints_no_done(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A failed Windows apply prints no closing done line."""

    def services(*_args: object, **_kwargs: object) -> None:
        """Fail the rebuild stage."""
        raise apply_module._ApplyError("rebuild broke")

    _failure_phases(monkeypatch, tmp_path, services=services)
    assert apply_module.main(Invocation("apply", (), frozenset(), {})) == 1
    out = capsys.readouterr().out
    assert "apply: done" not in out


def test_a_service_step_receives_the_report_and_stage(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The service dispatcher keeps the caller's non-None report and stage."""
    report = stream.Report(frozenset({"apply"}), tmp_path / "apply.log")
    seen: list[tuple[stream.Report | None, str]] = []

    def run(
        argv: object, *, report: stream.Report | None = None, stage: str = ""
    ) -> int:
        """Record the threaded options and answer success."""
        del argv
        seen.append((report, stage))
        return 0

    monkeypatch.setattr(apply_module.service_entries, "run", run)
    apply_module._service(
        "caddy", "--enabled", "true", report=report, stage="pre-apply"
    )
    assert seen == [(report, "pre-apply")]


def _failure_phases(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, *, services: object
) -> Path:
    """Install successful phases with only services replaced by the test."""
    root = tmp_path / "repo"
    root.mkdir()
    paths = _paths_at(root)
    monkeypatch.setattr(apply_module.log_management, "repo_root", lambda: root)
    monkeypatch.setattr(apply_module.user_registry, "assemble", lambda _root: {})
    monkeypatch.setattr(apply_module, "_paths", lambda root, document: paths)
    monkeypatch.setattr(apply_module.getpass, "getuser", lambda: "admin")
    monkeypatch.setattr(apply_module.history, "record", lambda *a, **kw: None)
    monkeypatch.setattr(apply_module, "_preflight", lambda *a, **kw: ((), ()))
    monkeypatch.setattr(apply_module, "_identity", lambda *a, **kw: None)
    monkeypatch.setattr(apply_module, "_wallpapers", lambda *a, **kw: "wall.png")
    monkeypatch.setattr(apply_module, "_dsc", lambda *a, **kw: ())
    monkeypatch.setattr(apply_module, "_toolchains", lambda *a, **kw: None)
    monkeypatch.setattr(apply_module, "_user_surfaces", lambda *a, **kw: None)
    monkeypatch.setattr(apply_module, "_services", services)
    monkeypatch.setattr(apply_module, "_post_apply", lambda *a, **kw: None)
    return root


def test_a_hidden_service_failure_has_one_summary_and_console_only_tail(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A hidden child failure is summarized once in the log; its tail is console-only."""
    completed = process.Completed(
        argv=("caddy", "--enabled", "true"),
        returncode=3,
        stdout="",
        stderr="line-one\nline-two\n",
    )

    def fail(argv: object, *, report: object = None, stage: str = "") -> int:
        """Raise the child failure a failing service step sees."""
        del argv, report, stage
        raise process.CommandFailed(completed)

    def services(
        *_args: object, report: stream.Report | None = None, stage: str = ""
    ) -> None:
        """Run one failing service through the real Windows service wrapper."""
        assert report is not None
        apply_module._service("caddy", "--enabled", "true", report=report, stage=stage)

    _failure_phases(monkeypatch, tmp_path, services=services)
    monkeypatch.setattr(apply_module.service_entries, "run", fail)
    monkeypatch.delenv(sudo.NONINTERACTIVE_ENV, raising=False)
    assert apply_module.main(Invocation("apply", (), frozenset(), {})) == 1
    captured = capsys.readouterr()
    log = next((tmp_path / "logs").glob("apply-*.log"))
    content = log.read_text(encoding="utf-8")
    summary = "apply: caddy --enabled true failed with exit status 3"
    assert captured.err.count(summary) == 1
    assert captured.err.count("failed with exit status 3") == 1
    assert "exited with status" not in captured.err
    assert content.count(summary) == 1
    assert f"log: {log}" in captured.err
    assert captured.err.count(str(log)) == 1
    assert captured.err.count("line-one") == 1
    assert captured.err.count("line-two") == 1
    assert content.count("line-one") == 0
    assert content.count("line-two") == 0
    assert f"see the full log: {log}" in captured.err


def test_a_shown_failure_summary_names_the_log_after_a_comma(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A verbose stage's summary joins the log path with a comma, never a semicolon."""
    completed = process.Completed(
        argv=("caddy", "--enabled", "true"), returncode=3, stdout="", stderr=""
    )

    def fail(argv: object, *, report: object = None, stage: str = "") -> int:
        """Raise the child failure a failing service step sees."""
        del argv, report, stage
        raise process.CommandFailed(completed)

    def services(
        *_args: object, report: stream.Report | None = None, stage: str = ""
    ) -> None:
        """Run one failing service through the real Windows service wrapper."""
        assert report is not None
        apply_module._service("caddy", "--enabled", "true", report=report, stage=stage)

    _failure_phases(monkeypatch, tmp_path, services=services)
    monkeypatch.setattr(apply_module.service_entries, "run", fail)
    monkeypatch.delenv(sudo.NONINTERACTIVE_ENV, raising=False)
    arguments = Invocation("apply", ("--verbose=apply",), frozenset(), {})
    assert apply_module.main(arguments) == 1
    err = capsys.readouterr().err
    log = next((tmp_path / "logs").glob("apply-*.log"))
    assert f"apply: caddy --enabled true failed with exit status 3, log: {log}" in err


def test_the_post_apply_summary_names_the_phase_and_step_once(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A failed post-apply entry names the failed step and the log once each."""
    post_apply_entry = apply_module._post_apply
    _failure_phases(monkeypatch, tmp_path, services=lambda *_a, **_k: None)
    monkeypatch.setattr(apply_module, "_post_apply", post_apply_entry)
    monkeypatch.setattr(apply_module.service_entries, "run", lambda *_a, **_k: 1)
    monkeypatch.delenv(sudo.NONINTERACTIVE_ENV, raising=False)
    arguments = Invocation("apply", ("--verbose=post-apply",), frozenset(), {})
    assert apply_module.main(arguments) == 1
    err = capsys.readouterr().err
    log = next((tmp_path / "logs").glob("apply-*.log"))
    assert f"apply: error: post-apply failed, log: {log}" in err
    assert err.count("post-apply") == 1


@pytest.mark.parametrize(
    ("verbose", "shown"),
    (("--verbose=pre-apply", False), ("--verbose=apply", True)),
)
def test_traceback_gating_uses_the_current_stage_report(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    verbose: str,
    shown: bool,
) -> None:
    """Only a report that shows the current stage traces an unexpected failure."""

    def services(*_args: object, **_kwargs: object) -> None:
        """Fail unexpectedly during the rebuild stage."""
        raise RuntimeError("surprise")

    _failure_phases(monkeypatch, tmp_path, services=services)
    monkeypatch.delenv(sudo.NONINTERACTIVE_ENV, raising=False)
    assert apply_module.main(Invocation("apply", (verbose,), frozenset(), {})) == 1
    captured = capsys.readouterr()
    assert "apply: services: RuntimeError: surprise" in captured.err
    assert ("Traceback (most recent call last)" in captured.err) is shown


def test_a_usage_error_is_written_to_the_run_log(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The Windows run log is open before option parsing records a usage error."""
    root = tmp_path / "repo"
    root.mkdir()
    monkeypatch.setattr(apply_module.log_management, "repo_root", lambda: root)
    assert apply_module.main(Invocation("apply", ("--mystery",), frozenset(), {})) == 2
    captured = capsys.readouterr()
    assert "apply: error: unknown option '--mystery'" in captured.err
    log = next((tmp_path / "logs").glob("apply-*.log"))
    content = log.read_text(encoding="utf-8")
    assert content.count("apply: error: unknown option '--mystery'") == 1


def _converging_apply(monkeypatch: pytest.MonkeyPatch, root: Path) -> None:
    """Install a checkout root and a convergence that succeeds without a step."""
    root.mkdir()
    monkeypatch.setattr(apply_module.log_management, "repo_root", lambda: root)
    monkeypatch.setattr(apply_module, "_apply", lambda *_args, **_kwargs: None)


def test_a_run_log_that_fails_to_close_reports_one_line_and_status_one(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A log whose close raises is one F1 summary and status 1, never a traceback."""
    _converging_apply(monkeypatch, tmp_path / "repo")

    def fail_close(_log: logs_settings.CappedLog) -> None:
        """Refuse to close the log, as a full or unwritable one does."""
        raise console.ApplyError("the run log is unwritable")

    monkeypatch.setattr(logs_settings.CappedLog, "close", fail_close)
    assert apply_module.main(Invocation("apply", (), frozenset(), {})) == 1
    err = capsys.readouterr().err
    summary = "pre-apply: ApplyError: the run log is unwritable"
    assert err.count(summary) == 1
    assert "Traceback (most recent call last)" not in err


def test_a_run_log_that_fails_to_open_reports_one_line_and_status_one(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A log whose open raises is one F1 summary and status 1, never a traceback."""
    _converging_apply(monkeypatch, tmp_path / "repo")

    def fail_claim(_path: Path, _label: str) -> logs_settings.CappedLog:
        """Refuse to open the log, as a log directory the run cannot write does."""
        raise OSError("run log: the log directory is not writable")

    monkeypatch.setattr(runlog.logs_settings, "claim", fail_claim)
    assert apply_module.main(Invocation("apply", (), frozenset(), {})) == 1
    err = capsys.readouterr().err
    summary = "pre-apply: ApplyError: run log: the log directory is not writable"
    assert err.count(summary) == 1
    assert "Traceback (most recent call last)" not in err
