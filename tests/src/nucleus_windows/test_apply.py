"""The Windows apply's command line, preflight, and pinning names."""

import re
from collections.abc import Mapping
from pathlib import Path
from typing import cast

import pytest

from nucleus import Invocation
from nucleus.core.jsonio import JSON
from nucleus.dsc import apply as dsc_apply
from nucleus.dsc import document as dsc_document
from nucleus_windows import apply as apply_module
from nucleus_windows import user_registry

"""Public API of this module."""
__all__: tuple[str, ...] = ()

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
    monkeypatch.setattr(apply_module.service_entries, "run", lambda argv: 3)
    with pytest.raises(apply_module._ApplyError, match="caddy failed with status 3"):
        apply_module._service("caddy", "--enabled", "true")


def test_a_returning_step_does_not_stop_the_apply(monkeypatch):
    """A zero status is the only signal the apply needs to continue."""
    monkeypatch.setattr(apply_module.service_entries, "run", lambda argv: 0)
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


def test_every_scheduled_task_embeds_the_checkout_root(tmp_path: Path) -> None:
    """The applied scheduler documents carry the concrete root, not the env var."""
    host = _ROOT / "src" / "nucleus_windows" / "host"
    repo_root = r"C:\Users\test\repo"
    for name in _SCHEDULER_DOCUMENTS:
        source = host / name
        resolved = dsc_apply.apply_configuration(
            source, repo_root=repo_root, temp_dir=tmp_path, run=False
        )
        assert resolved != source, name
        text = resolved.read_text()
        assert dsc_apply.REPO_ROOT_TOKEN not in text, name
        actions = _scheduler_actions(dsc_document.load(resolved))
        assert actions, name
        for action in actions:
            assert "$env:NUCLEUS_REPO_ROOT" not in action, name
            assert "NUCLEUS_REPO_ROOT not set" not in action, name
            if "python-handover.ps1" in action:
                assert f"$RepoRoot = '{repo_root}'" in action, name


"""A checkout root carrying an apostrophe and a space."""
_APOSTROPHE_ROOT = r"C:\Users\O'Brien\My Repo"


def test_nested_powershell_commands_escape_their_literals(tmp_path: Path) -> None:
    """Nested pwsh -Command strings wrap only escaped values in single quotes."""
    host = _ROOT / "src" / "nucleus_windows" / "host"
    escaped_root = _APOSTROPHE_ROOT.replace("'", "''")
    for name in _SCHEDULER_DOCUMENTS:
        resolved = dsc_apply.apply_configuration(
            host / name, repo_root=_APOSTROPHE_ROOT, temp_dir=tmp_path, run=False
        )
        actions = _scheduler_actions(dsc_document.load(resolved))
        assert actions, name
        for action in actions:
            assert _APOSTROPHE_ROOT not in action, name
            if "python-handover.ps1" in action:
                assert f"$RepoRoot = '{escaped_root}'" in action, name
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
        lambda minimum: seen.append(minimum),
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

    def fail(_minimum: int) -> None:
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
