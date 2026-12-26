"""Pin the managed-service enable and repair passes."""

import json
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path

import pytest

from nucleus.core import process, stream
from nucleus.core.jsonio import JSON
from nucleus_windows import managed_services
from nucleus_windows.managed_services import (
    ManagedServiceError,
    enable_managed_service_set,
    repair_managed_service_set,
)

"""Public API of this test module (empty)."""
__all__ = ()

"""The enable-cleared ids the repair pass takes as its targets."""
_TARGETS = ("\\NucleusCloudMount\\NucleusCloudMount-iCloud",)


class _Probe:
    """The fixed answer every probe gets, plus the programs the passes ran."""

    stdout: str
    returncode: int
    scripts: list[str]

    def __init__(self) -> None:
        """Start from a silent, successful probe with nothing recorded."""
        self.stdout = ""
        self.returncode = 0
        self.scripts = []


def _completed(
    returncode: int = 0, stdout: str = "", stderr: str = ""
) -> process.Completed:
    """Return a canned child result."""
    return process.Completed(
        argv=("powershell",), returncode=returncode, stdout=stdout, stderr=stderr
    )


def _registry(tmp_path: Path, entries: Mapping[str, JSON]) -> Path:
    """Write a services registry with ``entries`` and return its path."""
    path = tmp_path / "services.json"
    path.write_text(json.dumps(entries), encoding="utf-8")
    return path


def _entry(host_entry: Mapping[str, JSON], display_name: str | None = None) -> JSON:
    """Return one registry entry whose Windows host row is ``host_entry``."""
    entry: dict[str, JSON] = {"hosts": {"Windows": dict(host_entry)}}
    if display_name is not None:
        entry["displayName"] = display_name
    return entry


@pytest.fixture
def scripts(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Capture every PowerShell program the passes run and answer it empty."""
    seen: list[str] = []

    def _run(argv: Sequence[str], **kwargs: object) -> process.Completed:
        """Answer one PowerShell program without spawning it."""
        del kwargs
        seen.append(argv[-1])
        return _completed()

    monkeypatch.setattr(managed_services.stream, "run", _run)
    return seen


@pytest.fixture
def probe(monkeypatch: pytest.MonkeyPatch) -> _Probe:
    """Answer every PowerShell program with one fixed result and record the programs."""
    canned = _Probe()

    def _run(argv: Sequence[str], **kwargs: object) -> process.Completed:
        """Answer one PowerShell program from the fixed result."""
        del kwargs
        canned.scripts.append(argv[-1])
        return _completed(
            returncode=canned.returncode,
            stdout=canned.stdout,
            stderr=canned.stdout,
        )

    monkeypatch.setattr(managed_services.stream, "run", _run)
    return canned


def test_a_missing_registry_names_the_enable_pass(tmp_path: Path) -> None:
    """The enable pass refuses a registry path that is not a file."""
    path = tmp_path / "absent.json"

    with pytest.raises(ManagedServiceError) as raised:
        enable_managed_service_set(path, "Windows")

    assert str(raised.value) == (
        f"Enable-ManagedServiceSet: registry not found at '{path}'"
    )


def test_a_missing_registry_names_the_repair_pass(tmp_path: Path) -> None:
    """The repair pass refuses a registry path that is not a file."""
    path = tmp_path / "absent.json"

    with pytest.raises(ManagedServiceError) as raised:
        repair_managed_service_set(path, "Windows", _TARGETS)

    assert str(raised.value) == (
        f"Repair-ManagedServiceSet: registry not found at '{path}'"
    )


def test_entries_without_a_host_row_are_dropped(
    tmp_path: Path, scripts: list[str]
) -> None:
    """An entry the host does not declare is not a managed target."""
    path = _registry(
        tmp_path,
        {
            "no-hosts": {},
            "other-host": {"hosts": {"NixOS": {"type": "nixos-systemctl"}}},
            "not-an-object": {"hosts": {"Windows": "nope"}},
            "omitted": _entry({"type": "omitted", "service": "nucleus-caddy"}),
            "live": _entry({"type": "windows-native", "service": "nucleus-caddy"}),
        },
    )

    assert enable_managed_service_set(path, "Windows") == ("live",)
    assert scripts == [
        "Set-Service -Name 'nucleus-caddy' -StartupType Automatic -ErrorAction Stop"
    ]


def test_the_enable_pass_emits_the_native_startup_program_without_starting(
    tmp_path: Path, scripts: list[str]
) -> None:
    """The enable pass emits StartupType Automatic and no Start-Service program."""
    path = _registry(
        tmp_path,
        {"caddy": _entry({"type": "windows-native", "service": "nucleus-caddy"})},
    )

    assert enable_managed_service_set(path, "Windows") == ("caddy",)
    assert scripts == [
        "Set-Service -Name 'nucleus-caddy' -StartupType Automatic -ErrorAction Stop"
    ]


def test_the_enable_pass_emits_the_scheduled_task_enable_program(
    tmp_path: Path, scripts: list[str]
) -> None:
    """The enable pass emits an enable for the task's folder and no start."""
    path = _registry(
        tmp_path,
        {
            "camilla": _entry(
                {"type": "windows-schtask", "taskPath": "\\NucleusCamillaDSP"}
            )
        },
    )

    assert enable_managed_service_set(path, "Windows") == ("camilla",)
    assert scripts == [
        (
            "Enable-ScheduledTask -TaskPath '\\' "
            "-TaskName 'NucleusCamillaDSP' -ErrorAction Stop"
        )
    ]


def test_native_program_boundary_emits_live_powershell_pipe(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The native arm emits the PowerShell command and options to the stream boundary."""
    path = _registry(
        tmp_path,
        {"caddy": _entry({"type": "windows-native", "service": "nucleus-caddy"})},
    )
    calls: list[tuple[tuple[str, ...], dict[str, object]]] = []

    def _run(argv: Sequence[str], **options: object) -> process.Completed:
        """Record the emitted PowerShell invocation without spawning it."""
        calls.append((tuple(argv), options))
        return _completed()

    monkeypatch.setattr(managed_services.stream, "run", _run)

    assert enable_managed_service_set(path, "Windows") == ("caddy",)
    assert len(calls) == 1
    argv, options = calls[0]
    assert argv == (
        managed_services.process.executable("powershell"),
        "-NoProfile",
        "-Command",
        "Set-Service -Name 'nucleus-caddy' -StartupType Automatic -ErrorAction Stop",
    )
    assert options["display"] is stream.Display.LIVE
    assert options["label"] == "managed-services"
    assert options["out"] is sys.stderr
    assert options["err"] is sys.stderr
    assert options["check"] is False


def test_the_enable_pass_leaves_a_user_autostart_row_alone(
    tmp_path: Path, scripts: list[str]
) -> None:
    """The HKCU Run carrier has no enable gate, so it is reported cleared unchanged."""
    path = _registry(
        tmp_path,
        {
            "camilla-gui": _entry(
                {"type": "windows-user-autostart", "service": "camilla"}
            )
        },
    )

    assert enable_managed_service_set(path, "Windows") == ("camilla-gui",)
    assert scripts == []


def test_the_enable_pass_refuses_an_unsupported_type(
    tmp_path: Path, scripts: list[str]
) -> None:
    """A host row the pass cannot clear names the type and the instance."""
    path = _registry(tmp_path, {"odd": _entry({"type": "macos-launchctl"})})

    with pytest.raises(ManagedServiceError) as raised:
        enable_managed_service_set(path, "Windows")

    assert (
        str(raised.value)
        == "Enable-ManagedServiceSet: unsupported type 'macos-launchctl' for odd"
    )
    assert scripts == []


def test_a_prefix_match_entry_expands_to_live_instances(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """One row per live task, displayed with its mount id and cleared as a task."""
    monkeypatch.setattr(
        managed_services.service_instance,
        "scheduled_tasks",
        lambda **kwargs: (
            ("\\NucleusCloudMount", "NucleusCloudMount-work"),
            ("\\NucleusCloudMount", "NucleusCloudMount-iCloud"),
            ("\\NucleusOther", "unrelated"),
        ),
    )
    path = _registry(
        tmp_path,
        {
            "cloud-drive": _entry(
                {
                    "type": "windows-schtask",
                    "prefixMatch": True,
                    "service": "NucleusCloudMount-",
                    "taskPath": "\\NucleusCloudMount",
                },
                "rclone cloud drive mounts",
            )
        },
    )
    displays: list[str] = []
    monkeypatch.setattr(
        managed_services,
        "_clear_gate",
        lambda row, **kwargs: displays.append(row.display_name),
    )

    assert enable_managed_service_set(path, "Windows") == (
        "\\NucleusCloudMount\\NucleusCloudMount-iCloud",
        "\\NucleusCloudMount\\NucleusCloudMount-work",
    )
    assert displays == [
        "rclone cloud drive mounts (iCloud)",
        "rclone cloud drive mounts (work)",
    ]


def test_the_enable_pass_reports_sorted_unique_ids(
    tmp_path: Path, scripts: list[str]
) -> None:
    """The cleared list is sorted and carries each id once."""
    path = _registry(
        tmp_path,
        {
            "b": _entry({"type": "windows-native", "service": "b-service"}),
            "a": _entry({"type": "windows-native", "service": "a-service"}),
        },
    )

    assert enable_managed_service_set(path, "Windows") == ("a", "b")
    assert len(scripts) == 2


def test_repair_refuses_a_target_the_registry_does_not_expand(
    tmp_path: Path, scripts: list[str]
) -> None:
    """A cleared id with no live row is an error, not a silent skip."""
    path = _registry(
        tmp_path,
        {"caddy": _entry({"type": "windows-native", "service": "nucleus-caddy"})},
    )

    with pytest.raises(ManagedServiceError) as raised:
        repair_managed_service_set(path, "Windows", ("ghost",))

    assert str(raised.value) == (
        "Repair-ManagedServiceSet: no live registry target for 'ghost'"
    )
    assert scripts == []


def test_repair_skips_blank_and_repeated_targets(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, scripts: list[str]
) -> None:
    """A blank target is ignored and each id is repaired at most once."""
    path = _registry(
        tmp_path,
        {"caddy": _entry({"type": "windows-native", "service": "nucleus-caddy"})},
    )

    def _run(argv: Sequence[str], **kwargs: object) -> process.Completed:
        """Answer the loaded-state probe as running and record every program."""
        del kwargs
        scripts.append(argv[-1])
        return _completed(stdout="Running Automatic\n")

    monkeypatch.setattr(managed_services.stream, "run", _run)

    repair_managed_service_set(path, "Windows", ("", " ", "caddy", "caddy"))

    assert len(scripts) == 1


def test_repair_leaves_a_loaded_service_alone(tmp_path: Path, probe: _Probe) -> None:
    """A running, enabled service is already converged."""
    probe.stdout = "Running Automatic\n"
    path = _registry(
        tmp_path,
        {"caddy": _entry({"type": "windows-native", "service": "nucleus-caddy"})},
    )

    repair_managed_service_set(path, "Windows", ("caddy",))

    assert len(probe.scripts) == 1


def test_repair_emits_the_create_or_update_and_start_program(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A stopped service emits the create-or-update-and-start PowerShell program."""
    path = _registry(
        tmp_path,
        {
            "caddy": _entry(
                {
                    "type": "windows-native",
                    "service": "nucleus-caddy",
                    "binaryPath": "C:\\nucleus\\caddy.exe",
                },
                "Caddy",
            )
        },
    )

    seen: list[str] = []

    def _run(argv: Sequence[str], **kwargs: object) -> process.Completed:
        """Answer the loaded-state probe as stopped and everything else as success."""
        del kwargs
        if "Start-Service" not in argv[-1]:
            return _completed(stdout="Stopped Automatic\n")
        seen.append(argv[-1])
        return _completed()

    monkeypatch.setattr(managed_services.stream, "run", _run)

    repair_managed_service_set(path, "Windows", ("caddy",))

    assert len(seen) == 1
    assert "sc.exe create 'nucleus-caddy'" in seen[0]
    assert "DisplayName= 'Caddy'" in seen[0]
    assert seen[0].strip().endswith("Start-Service -Name 'nucleus-caddy'")


def test_repair_emits_the_scm_command_line_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Without a registry binary path, repair reads the command line through CIM."""
    seen: list[str] = []

    def _run(argv: Sequence[str], **kwargs: object) -> process.Completed:
        """Answer the probe as missing and the CIM read as a command line."""
        del kwargs
        seen.append(argv[-1])
        if "Get-CimInstance" in argv[-1]:
            return _completed(stdout="C:\\nucleus\\caddy.exe run\n")
        if "Get-Service" in argv[-1]:
            return _completed(
                returncode=1,
                stderr="Cannot find any service with name 'nucleus-caddy'.",
            )
        return _completed()

    monkeypatch.setattr(managed_services.stream, "run", _run)
    path = _registry(
        tmp_path,
        {"caddy": _entry({"type": "windows-native", "service": "nucleus-caddy"})},
    )

    repair_managed_service_set(path, "Windows", ("caddy",))

    assert "binPath= 'C:\\nucleus\\caddy.exe run'" in seen[-1]


def test_repair_refuses_to_bootstrap_without_a_command_line(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An absent service with no command line anywhere is an error naming the target."""

    def _run(argv: Sequence[str], **kwargs: object) -> process.Completed:
        """Answer every probe as absent."""
        del kwargs
        if "Get-Service" in argv[-1]:
            return _completed(
                returncode=1, stderr="Cannot find any service with name 'x'."
            )
        return _completed()

    monkeypatch.setattr(managed_services.stream, "run", _run)
    path = _registry(
        tmp_path,
        {"caddy": _entry({"type": "windows-native", "service": "nucleus-caddy"})},
    )

    with pytest.raises(ManagedServiceError) as raised:
        repair_managed_service_set(path, "Windows", ("caddy",))

    assert str(raised.value) == (
        "Repair-ManagedServiceSet: no SCM definition for 'caddy'; "
        "cannot bootstrap without a binary path"
    )


def test_repair_raises_when_the_loaded_probe_fails(
    tmp_path: Path, probe: _Probe
) -> None:
    """Access denied is a failure, never a not-loaded answer."""
    probe.stdout = "Access is denied."
    probe.returncode = 1
    path = _registry(
        tmp_path,
        {"caddy": _entry({"type": "windows-native", "service": "nucleus-caddy"})},
    )

    with pytest.raises(ManagedServiceError) as raised:
        repair_managed_service_set(path, "Windows", ("caddy",))

    assert (
        str(raised.value)
        == "loaded-state probe for nucleus-caddy failed: Access is denied."
    )


def test_repair_raises_when_the_command_line_read_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A failed CIM read is an error so repair cannot create an empty command line."""

    def _run(argv: Sequence[str], **kwargs: object) -> process.Completed:
        """Answer the probe as absent and the CIM read as a failure."""
        del kwargs
        if "Get-CimInstance" in argv[-1]:
            return _completed(returncode=1, stderr="access denied")
        return _completed(returncode=1, stderr="not found")

    monkeypatch.setattr(managed_services.stream, "run", _run)
    path = _registry(
        tmp_path,
        {"caddy": _entry({"type": "windows-native", "service": "nucleus-caddy"})},
    )

    with pytest.raises(ManagedServiceError) as raised:
        repair_managed_service_set(path, "Windows", ("caddy",))

    assert str(raised.value) == (
        "could not read the SCM definition of nucleus-caddy: access denied"
    )


def test_repair_leaves_an_enabled_task_alone(tmp_path: Path, probe: _Probe) -> None:
    """A task that is still enabled after convergence needs no repair."""
    probe.stdout = "True\n"
    path = _registry(
        tmp_path,
        {
            "camilla": _entry(
                {"type": "windows-schtask", "taskPath": "\\NucleusCamillaDSP"}
            )
        },
    )

    repair_managed_service_set(path, "Windows", ("camilla",))

    assert len(probe.scripts) == 1


def test_repair_enables_a_disabled_task(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A task re-registration left disabled is enabled again."""
    seen: list[str] = []

    def _run(argv: Sequence[str], **kwargs: object) -> process.Completed:
        """Answer the probe as disabled and record the enable."""
        del kwargs
        seen.append(argv[-1])
        if "Get-ScheduledTask" in argv[-1]:
            return _completed(stdout="False\n")
        return _completed()

    monkeypatch.setattr(managed_services.stream, "run", _run)
    path = _registry(
        tmp_path,
        {
            "camilla": _entry(
                {"type": "windows-schtask", "taskPath": "\\NucleusCamillaDSP"}
            )
        },
    )

    repair_managed_service_set(path, "Windows", ("camilla",))

    assert seen[-1] == (
        "Enable-ScheduledTask -TaskPath '\\' "
        "-TaskName 'NucleusCamillaDSP' -ErrorAction Stop"
    )


def test_repair_enables_an_unregistered_task(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An unregistered task reads as absent and is enabled through the cmdlet."""
    seen: list[str] = []

    def _run(argv: Sequence[str], **kwargs: object) -> process.Completed:
        """Answer the probe as unregistered and record the enable."""
        del kwargs
        seen.append(argv[-1])
        if "Get-ScheduledTask" in argv[-1]:
            return _completed(stdout="")
        return _completed()

    monkeypatch.setattr(managed_services.stream, "run", _run)
    path = _registry(
        tmp_path,
        {
            "camilla": _entry(
                {"type": "windows-schtask", "taskPath": "\\NucleusCamillaDSP"}
            )
        },
    )

    repair_managed_service_set(path, "Windows", ("camilla",))

    assert seen[-1].startswith("Enable-ScheduledTask")


def test_repair_raises_when_the_task_probe_fails(tmp_path: Path, probe: _Probe) -> None:
    """A terminating task probe failure raises before any target is touched."""
    probe.stdout = "The service cannot be found."
    probe.returncode = 1
    path = _registry(
        tmp_path,
        {
            "camilla": _entry(
                {"type": "windows-schtask", "taskPath": "\\NucleusCamillaDSP"}
            )
        },
    )

    with pytest.raises(ManagedServiceError) as raised:
        repair_managed_service_set(path, "Windows", ("camilla",))

    assert str(raised.value) == (
        "loaded-state probe for NucleusCamillaDSP failed: The service cannot be found."
    )


def test_repair_leaves_a_user_autostart_row_alone(
    tmp_path: Path, scripts: list[str]
) -> None:
    """The HKCU Run carrier has no loaded state to probe or restart."""
    path = _registry(
        tmp_path,
        {
            "camilla-gui": _entry(
                {"type": "windows-user-autostart", "service": "camilla"}
            )
        },
    )

    repair_managed_service_set(path, "Windows", ("camilla-gui",))

    assert scripts == []


def test_repair_refuses_an_unsupported_type(tmp_path: Path, scripts: list[str]) -> None:
    """A host row the repair pass cannot act on names the type and the target."""
    path = _registry(tmp_path, {"odd": _entry({"type": "macos-launchctl"})})

    with pytest.raises(ManagedServiceError) as raised:
        repair_managed_service_set(path, "Windows", ("odd",))

    assert (
        str(raised.value)
        == "Repair-ManagedServiceSet: unsupported type 'macos-launchctl' for odd"
    )
    assert scripts == []
