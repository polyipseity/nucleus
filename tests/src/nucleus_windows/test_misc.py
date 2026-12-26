"""Pin the four Windows helpers in :mod:`nucleus_windows.misc`."""

import errno
import json
import os
import sys
from collections.abc import Callable, Sequence
from pathlib import Path

import pytest

from nucleus.core import process, stream
from nucleus_windows import misc

"""Public API of this test module (empty)."""
__all__ = ()

"""The platform this test process actually runs on."""
_HOST_PLATFORM = sys.platform

"""The line a host with no 7-Zip CLI reports."""
_NO_SEVEN_ZIP = (
    "archiving-stack: error: warning — 7z.exe not found in PATH; "
    "archive extraction may fail.\n"
)

"""The catalog the Windows gateway and the POSIX secret args both read."""
_SHIPPED_CATALOG = (
    Path(__file__).resolve().parents[3]
    / "src"
    / "nucleus"
    / "environment"
    / "env-secrets.json"
)

"""The line that closes a check which found anything missing."""
_WARNED = (
    "archiving-stack: error: archiving stack health check completed with "
    "warnings. See messages above.\n"
)


def _completed(
    returncode: int = 0, stdout: str = "", stderr: str = ""
) -> process.Completed:
    """Return a canned child result."""
    return process.Completed(
        argv=(), returncode=returncode, stdout=stdout, stderr=stderr
    )


def _exe(name: str) -> str:
    """Return the file name ``process.executable`` resolves for ``name`` here."""
    return process.executable(name)


def _children(
    monkeypatch: pytest.MonkeyPatch,
    *,
    stdout: str = "",
    spawn_error: OSError | None = None,
) -> list[tuple[str, ...]]:
    """Answer every child from a canned result and record the argv of each."""
    calls: list[tuple[str, ...]] = []

    def run(argv: Sequence[str], **_options: object) -> process.Completed:
        """Record the command and answer the canned result, or fail to spawn."""
        calls.append(tuple(argv))
        if spawn_error is not None:
            raise spawn_error
        return _completed(stdout=stdout)

    monkeypatch.setattr(stream, "run", run)
    return calls


def _archiving_host(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    *,
    seven_zip: str | None = None,
    application: bool = False,
) -> None:
    """Point the probe at a fake PATH entry and Program Files tree."""
    monkeypatch.setattr(misc.shutil, "which", lambda _name: seven_zip)
    program_files = tmp_path / "Program Files"
    program_files.mkdir()
    if application:
        (program_files / "7-Zip").mkdir()
    monkeypatch.setenv("ProgramFiles", str(program_files))


def test_a_healthy_archiving_stack_reports_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Both probes pass, so the check is true and writes no line."""
    _archiving_host(monkeypatch, tmp_path, seven_zip="/bin/7z.exe", application=True)
    calls = _children(monkeypatch)
    assert misc.check_archiving_stack() is True
    assert calls == [("/bin/7z.exe", "--help")]
    assert capsys.readouterr().out == ""


def test_a_missing_cli_and_application_report_both_warnings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Neither 7-Zip component is present, so each reports and the summary follows."""
    _archiving_host(monkeypatch, tmp_path)
    monkeypatch.setattr(
        stream, "run", lambda *_a, **_o: pytest.fail("no child may spawn")
    )
    assert misc.check_archiving_stack() is False
    assert capsys.readouterr().err == (
        _NO_SEVEN_ZIP + f"archiving-stack: error: warning — 7-Zip not found in "
        f"{tmp_path / 'Program Files'}; GUI archive handler may be unavailable.\n"
        + _WARNED
    )


def test_a_cli_that_cannot_be_spawned_reports_its_own_text(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A spawn failure is the warning, while a discarded exit status is not one."""
    _archiving_host(monkeypatch, tmp_path, seven_zip="/bin/7z.exe", application=True)
    _children(monkeypatch, spawn_error=OSError(errno.ENOEXEC, "Exec format error"))
    assert misc.check_archiving_stack() is False
    assert capsys.readouterr().err == (
        "archiving-stack: error: warning — 7z.exe exists but --help failed: "
        "[Errno 8] Exec format error\n" + _WARNED
    )


def test_an_unset_program_files_raises_the_null_path_text(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An unset ``ProgramFiles`` is an error, not a relative directory."""
    _archiving_host(monkeypatch, tmp_path, seven_zip="/bin/7z.exe", application=True)
    monkeypatch.delenv("ProgramFiles", raising=False)
    _children(monkeypatch)
    with pytest.raises(misc.MiscError) as raised:
        misc.check_archiving_stack()
    assert str(raised.value) == (
        "Cannot bind argument to parameter 'Path' because it is null."
    )


def test_an_absent_service_is_created_with_its_description(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Creation passes the bin path, start type, and display name, then starts it."""
    calls = _children(monkeypatch)
    misc.set_nucleus_service(
        "nucleus-caddy",
        '"C:\\bin\\caddy.exe" run',
        "nucleus Caddy HTTPS proxy",
        "managed TLS ingress",
    )
    assert calls == [
        (
            _exe("powershell"),
            "-NoProfile",
            "-Command",
            (
                "\n$service = Get-Service -Name "
                "'nucleus-caddy' -ErrorAction SilentlyContinue\n"
                "if ($null -eq $service) { '' } else { [string]$service.Status }\n"
            ),
        ),
        (
            _exe("sc"),
            "create",
            "nucleus-caddy",
            "binPath=",
            '"C:\\bin\\caddy.exe" run',
            "start=",
            "Automatic",
            "DisplayName=",
            "nucleus Caddy HTTPS proxy",
        ),
        (_exe("sc"), "description", "nucleus-caddy", "managed TLS ingress"),
        (
            _exe("powershell"),
            "-NoProfile",
            "-Command",
            "Start-Service -Name 'nucleus-caddy'",
        ),
    ]


def test_creation_without_a_description_skips_that_call(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An empty description creates no description call."""
    calls = _children(monkeypatch)
    misc.set_nucleus_service("nucleus-redis", "redis-server.exe", "nucleus Redis")
    assert [call[:2] for call in calls[1:]] == [
        (_exe("sc"), "create"),
        (_exe("powershell"), "-NoProfile"),
    ]


def test_a_running_service_is_stopped_and_reconfigured(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An existing running service is stopped before ``sc.exe config`` rewrites it."""
    calls = _children(monkeypatch, stdout="Running\n")
    misc.set_nucleus_service(
        "nucleus-postgres", "postgres.exe", "nucleus PostgreSQL", start_type="Manual"
    )
    assert calls[1:] == [
        (
            _exe("powershell"),
            "-NoProfile",
            "-Command",
            "Stop-Service -Name 'nucleus-postgres' -Force",
        ),
        (
            _exe("sc"),
            "config",
            "nucleus-postgres",
            "binPath=",
            "postgres.exe",
            "start=",
            "Manual",
        ),
        (
            _exe("powershell"),
            "-NoProfile",
            "-Command",
            "Start-Service -Name 'nucleus-postgres'",
        ),
    ]


def test_a_stopped_service_is_reconfigured_without_a_stop(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A service already stopped goes straight to the reconfiguration."""
    calls = _children(monkeypatch, stdout="Stopped\n")
    misc.set_nucleus_service("nucleus-litellm", "pwsh.exe", "nucleus LiteLLM")
    assert [call[:3] for call in calls[1:]] == [
        (_exe("sc"), "config", "nucleus-litellm"),
        (_exe("powershell"), "-NoProfile", "-Command"),
    ]


def test_a_dry_run_reports_every_gated_step_and_performs_none(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """An absent service reports the create and the start, and spawns only the probe."""
    calls = _children(monkeypatch)
    misc.set_nucleus_service("nucleus-bun", "bun.exe", "nucleus Bun", dry_run=True)
    assert [call[0] for call in calls] == [_exe("powershell")]
    assert capsys.readouterr().out == (
        'What if: Performing the operation "Create service" on target '
        '"nucleus-bun".\n'
        'What if: Performing the operation "Start service" on target "nucleus-bun".\n'
    )


def test_removing_a_running_service_stops_then_deletes_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A running service is stopped before ``sc.exe delete`` removes it."""
    calls = _children(monkeypatch, stdout="Running\n")
    misc.remove_nucleus_service("nucleus-caddy")
    assert calls[1:] == [
        (
            _exe("powershell"),
            "-NoProfile",
            "-Command",
            "Stop-Service -Name 'nucleus-caddy' -Force",
        ),
        (_exe("sc"), "delete", "nucleus-caddy"),
    ]


def test_removing_an_absent_service_does_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An absent service is the converged state, so only the probe runs."""
    calls = _children(monkeypatch)
    misc.remove_nucleus_service("nucleus-caddy")
    assert [call[0] for call in calls] == [_exe("powershell")]


def test_a_dry_run_removal_reports_and_keeps_the_service(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The gate comes before the stop, so a dry pass touches nothing but the probe."""
    calls = _children(monkeypatch, stdout="Running\n")
    misc.remove_nucleus_service("nucleus-caddy", dry_run=True)
    assert [call[0] for call in calls] == [_exe("powershell")]
    assert capsys.readouterr().out == (
        'What if: Performing the operation "Remove service" on target '
        '"nucleus-caddy".\n'
    )


def _hub_roots(tmp_path: Path) -> tuple[Path, Path]:
    """Create both nucleus roots below ``tmp_path`` and return them."""
    user = tmp_path / "local" / "nucleus"
    system = tmp_path / "programdata" / "nucleus"
    user.mkdir(parents=True)
    system.mkdir(parents=True)
    return user, system


def _create_entry(
    link: Path,
    target: Path,
    create: Callable[[Path, Path], None],
) -> None:
    """Create a real junction on Windows or a symlink stand-in elsewhere."""
    if _HOST_PLATFORM == "win32":
        create(link, target)
    else:
        link.symlink_to(target, target_is_directory=True)


def _fake_junctions(
    monkeypatch: pytest.MonkeyPatch,
) -> list[tuple[Path, Path, stream.Report | None, str]]:
    """Record junction requests while creating real junctions on Windows."""
    calls: list[tuple[Path, Path, stream.Report | None, str]] = []
    original = misc._create_junction

    def create(
        link: Path,
        target: Path,
        *,
        report: stream.Report | None = None,
        stage: str = "rebuild",
    ) -> None:
        """Record the request and create the host-appropriate entry at ``link``."""
        calls.append((link, target, report, stage))
        if _HOST_PLATFORM == "win32":
            original(link, target, report=report, stage=stage)
            return
        link.symlink_to(target, target_is_directory=True)

    monkeypatch.setattr(misc, "_create_junction", create)
    return calls


def test_the_hub_is_created_with_both_junctions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The hub directory and both entries are created and reported in one line."""
    monkeypatch.setattr(misc.sys, "platform", "win32")
    calls = _fake_junctions(monkeypatch)
    user, system = _hub_roots(tmp_path)
    home = tmp_path / "home"
    home.mkdir()
    misc.create_hub(home, local_app_data=user, program_data=system)
    hub = home / ".nucleus"
    assert (hub / "user").resolve() == user
    assert (hub / "system").resolve() == system
    assert calls == [
        (hub / "user", user, None, "rebuild"),
        (hub / "system", system, None, "rebuild"),
    ]
    assert capsys.readouterr().out == (
        f"New-NucleusHub: created hub at '{hub}' (user -> '{user}', "
        f"system -> '{system}')\n"
    )


def test_the_hub_carries_the_callers_report_and_stage_to_its_junctions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The hub passes the apply report and stage through to each junction child."""
    monkeypatch.setattr(misc.sys, "platform", "win32")
    calls = _fake_junctions(monkeypatch)
    user, system = _hub_roots(tmp_path)
    home = tmp_path / "home"
    home.mkdir()
    report = stream.Report(frozenset({"refresh"}), tmp_path / "apply.log")
    misc.create_hub(
        home,
        local_app_data=user,
        program_data=system,
        report=report,
        stage="post-apply",
    )
    hub = home / ".nucleus"
    assert calls == [
        (hub / "user", user, report, "post-apply"),
        (hub / "system", system, report, "post-apply"),
    ]


def test_a_hub_entry_pointing_elsewhere_is_recreated(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An entry that already points where it should is left alone; a moved one is replaced."""
    monkeypatch.setattr(misc.sys, "platform", "win32")
    user, system = _hub_roots(tmp_path)
    wrong = tmp_path / "wrong"
    wrong.mkdir()
    home = tmp_path / "home"
    hub = home / ".nucleus"
    hub.mkdir(parents=True)
    real_create = misc._create_junction
    _create_entry(hub / "user", wrong, real_create)
    calls = _fake_junctions(monkeypatch)
    misc.create_hub(home, local_app_data=user, program_data=system)
    assert (home / ".nucleus" / "user").resolve() == user
    misc.create_hub(home, local_app_data=user, program_data=system)
    assert (home / ".nucleus" / "user").resolve() == user
    assert calls == [
        (home / ".nucleus" / "user", user, None, "rebuild"),
        (home / ".nucleus" / "system", system, None, "rebuild"),
    ]


def test_a_real_directory_at_a_hub_entry_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A directory carrying files is not deleted to make room for the junction."""
    monkeypatch.setattr(misc.sys, "platform", "win32")
    calls = _fake_junctions(monkeypatch)
    user, system = _hub_roots(tmp_path)
    home = tmp_path / "home"
    (home / ".nucleus" / "user").mkdir(parents=True)
    with pytest.raises(misc.MiscError) as raised:
        misc.create_hub(home, local_app_data=user, program_data=system)
    assert str(raised.value) == (
        f"New-NucleusHub: refused to replace the directory {home / '.nucleus' / 'user'}"
    )
    assert calls == []


def test_junction_creation_runs_new_item_in_powershell_under_the_hub_label(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The junction PowerShell child carries the hub label, report, stage, and checks."""
    link = tmp_path / "user's hub"
    target = tmp_path / "root's target"
    target.mkdir()
    report = stream.Report(frozenset(), tmp_path / "apply.log")
    calls: list[tuple[tuple[str, ...], dict[str, object]]] = []

    def run(argv: Sequence[str], **options: object) -> process.Completed:
        """Record the child request and answer success."""
        calls.append((tuple(argv), dict(options)))
        return _completed()

    monkeypatch.setattr(stream, "run", run)
    misc._create_junction(link, target, report=report, stage="post-apply")
    assert len(calls) == 1
    argv, options = calls[0]
    quoted_link = "'" + str(link).replace("'", "''") + "'"
    quoted_target = "'" + str(target.resolve()).replace("'", "''") + "'"
    script = (
        "$ErrorActionPreference = 'Stop'\n"
        f"New-Item -ItemType Junction -Path {quoted_link} "
        f"-Target {quoted_target} -ErrorAction Stop | Out-Null"
    )
    assert argv == (_exe("powershell"), "-NoProfile", "-Command", script)
    assert options["display"] is stream.Display.LIVE
    assert options["label"] == "New-NucleusHub"
    assert options["out"] is sys.stderr
    assert options["err"] is sys.stderr
    assert options["check"] is True
    assert options["report"] is report
    assert options["stage"] == "post-apply"


def test_powershell_defaults_to_the_system_service_label(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A service PowerShell child keeps the system-service label by default."""
    calls: list[dict[str, object]] = []

    def run(argv: Sequence[str], **options: object) -> process.Completed:
        """Record the child request and answer success."""
        calls.append(dict(options))
        return _completed()

    monkeypatch.setattr(stream, "run", run)
    misc._powershell("Get-Service")
    assert len(calls) == 1
    assert calls[0]["label"] == "system-service"


def test_a_failed_junction_child_becomes_a_misc_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A PowerShell refusal becomes a MiscError naming the link and target."""
    link = tmp_path / ".nucleus" / "user"
    target = tmp_path / "nucleus"
    target.mkdir()

    def run(argv: Sequence[str], **_options: object) -> process.Completed:
        """Fail the child the way ``stream.run`` reports a non-zero status."""
        raise process.CommandFailed(
            process.Completed(
                argv=tuple(argv), returncode=5, stdout="", stderr="Access denied"
            )
        )

    monkeypatch.setattr(stream, "run", run)
    with pytest.raises(misc.MiscError) as raised:
        misc._create_junction(link, target)
    assert str(raised.value) == (
        f"New-NucleusHub: failed to create junction '{link}' -> '{target}': "
        f"{_exe('powershell')} exited with status 5"
    )


@pytest.mark.skipif(
    _HOST_PLATFORM != "win32",
    reason="real Windows junction reparse points exist only on Windows",
)
def test_a_real_hub_junction_is_created_and_repointed(tmp_path: Path) -> None:
    """The hub creates real junctions without symlink privilege and moves one."""
    user, system = _hub_roots(tmp_path)
    home = tmp_path / "home"
    home.mkdir()
    misc.create_hub(home, local_app_data=user, program_data=system)
    hub = home / ".nucleus"
    assert (hub / "user").is_junction()
    assert (hub / "user").resolve() == user
    assert (hub / "system").is_junction()
    assert (hub / "system").resolve() == system
    assert not (hub / "user").is_symlink()
    moved_local = tmp_path / "moved-local"
    moved_user = moved_local / "nucleus"
    moved_user.mkdir(parents=True)
    misc.create_hub(home, local_app_data=moved_local, program_data=system)
    assert (hub / "user").is_junction()
    assert (hub / "user").resolve() == moved_user
    assert (hub / "system").resolve() == system


def test_a_missing_hub_root_raises_the_null_path_text(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An unset root raises the null path error."""
    monkeypatch.setattr(misc.sys, "platform", "win32")
    monkeypatch.delenv("LOCALAPPDATA", raising=False)
    home = tmp_path / "home"
    home.mkdir()
    with pytest.raises(misc.MiscError) as raised:
        misc.create_hub(home)
    assert str(raised.value) == (
        "Cannot bind argument to parameter 'Path' because it is null."
    )


def test_a_dry_run_hub_reports_the_whole_operation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """One gate covered the directory and both entries, so one line covers them."""
    home = tmp_path / "home"
    misc.create_hub(home, dry_run=True)
    assert capsys.readouterr().out == (
        'What if: Performing the operation "create the .nucleus hub directory and '
        f'its user/system junctions" on target "{home / ".nucleus"}".\n'
    )
    assert not (home / ".nucleus").exists()


def _catalog(path: Path, secrets: object) -> Path:
    """Write a catalog document carrying ``secrets`` and return its path."""
    path.write_text(json.dumps({"secrets": secrets}), encoding="utf-8")
    return path


def test_only_the_litellm_entries_are_selected(tmp_path: Path) -> None:
    """The consumers list is the filter's only meaning, and the entries keep their order."""
    catalog = _catalog(
        tmp_path / "env-secrets.json",
        [
            {"consumers": ["litellm"], "envVar": "KEY_A", "name": "env_key_a"},
            {"consumers": ["other"], "envVar": "KEY_B", "name": "env_key_b"},
            {"envVar": "KEY_C", "name": "env_key_c"},
            {"consumers": ["git", "LiteLLM"], "envVar": "KEY_D", "name": "env_key_d"},
        ],
    )
    assert misc.litellm_key_specs(catalog) == (
        misc.KeySpec(name="env_key_a", env_var="KEY_A"),
        misc.KeySpec(name="env_key_d", env_var="KEY_D"),
    )


def test_a_scalar_consumers_value_is_one_member(tmp_path: Path) -> None:
    """A scalar ``consumers`` value counts as a one-member list."""
    catalog = _catalog(
        tmp_path / "env-secrets.json",
        [{"consumers": "litellm", "envVar": "KEY_A", "name": "env_key_a"}],
    )
    assert misc.litellm_key_specs(catalog) == (
        misc.KeySpec(name="env_key_a", env_var="KEY_A"),
    )


def test_a_missing_catalog_raises_its_own_text(tmp_path: Path) -> None:
    """A missing repository input stops the apply rather than yielding no keys."""
    catalog = tmp_path / "env-secrets.json"
    with pytest.raises(misc.MiscError) as raised:
        misc.litellm_key_specs(catalog)
    assert str(raised.value) == f"env-secrets catalog not found: {catalog}"


def test_a_catalog_without_a_secrets_array_raises_its_own_text(
    tmp_path: Path,
) -> None:
    """A catalog that carries no secrets answers that, naming the file it read."""
    path = tmp_path / "env-secrets.json"
    path.write_text(
        json.dumps({"$schema": "./env-secrets.schema.json"}), encoding="utf-8"
    )
    with pytest.raises(misc.MiscError) as raised:
        misc.litellm_key_specs(path)
    assert str(raised.value) == f"env-secrets catalog has no 'secrets' array: {path}"


def test_a_malformed_catalog_raises_the_parse_text(tmp_path: Path) -> None:
    """Malformed JSON stops the apply with a ``ValueError``."""
    path = tmp_path / "env-secrets.json"
    path.write_text("{", encoding="utf-8")
    with pytest.raises(ValueError) as raised:
        misc.litellm_key_specs(path)
    assert str(raised.value).startswith(f"{path}: invalid JSON: ")


def test_a_lone_secret_object_without_consumers_selects_nothing(
    tmp_path: Path,
) -> None:
    """A lone object is read as a one-member list, so one with no consumers selects nothing."""
    path = tmp_path / "env-secrets.json"
    path.write_text(
        json.dumps({"secrets": {"envVar": "KEY_A", "name": "env_key_a"}}),
        encoding="utf-8",
    )
    assert misc.litellm_key_specs(path) == ()


def test_an_entry_missing_its_fields_yields_empty_strings(tmp_path: Path) -> None:
    """An absent field reads as an empty string."""
    catalog = _catalog(
        tmp_path / "env-secrets.json", [{"consumers": ["litellm"]}, "not an object"]
    )
    assert misc.litellm_key_specs(catalog) == (misc.KeySpec(name="", env_var=""),)


def test_the_catalog_is_read_from_the_absolute_path_it_is_given(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The read takes the path as given, never resolving through the working directory."""
    catalog = _catalog(tmp_path / "env-secrets.json", [])
    monkeypatch.chdir(tmp_path.parent)
    assert misc.litellm_key_specs(catalog) == ()
    assert os.path.isabs(catalog)


def test_the_shipped_catalog_selects_bare_names_not_paths() -> None:
    """The Windows wrapper joins each name onto its own secrets directory.

    A path in the catalog would escape that directory, so every shipped entry
    must be a bare name; every shipped entry is currently a litellm consumer, so
    this is also the only assertion that reads the real catalog's names.
    """
    specs = misc.litellm_key_specs(_SHIPPED_CATALOG)

    assert specs
    for spec in specs:
        assert "/" not in spec.name
        assert "\\" not in spec.name
        assert spec.name[1:2] != ":"


def test_the_shipped_catalog_excludes_an_injected_other_consumer(
    tmp_path: Path,
) -> None:
    """The real catalog cannot discriminate, so one foreign consumer is injected.

    Every shipped secret is a litellm consumer, which means a filter that
    selected everything would agree with the real catalog. Adding one entry with
    a different consumer is the only input on which a working filter and a
    broken one differ.
    """
    document = json.loads(_SHIPPED_CATALOG.read_text(encoding="utf-8"))
    injected = {
        "consumers": ["other-service"],
        "envVar": "KEY_INJECTED_OTHER_SERVICE",
        "name": "env_key_injected_other_service",
    }
    document["secrets"].append(injected)
    perturbed = tmp_path / "env-secrets.json"
    perturbed.write_text(json.dumps(document), encoding="utf-8")

    assert len(document["secrets"]) == len(misc.litellm_key_specs(_SHIPPED_CATALOG)) + 1
    assert misc.litellm_key_specs(perturbed) == misc.litellm_key_specs(_SHIPPED_CATALOG)
    assert injected["name"] not in [
        spec.name for spec in misc.litellm_key_specs(perturbed)
    ]
