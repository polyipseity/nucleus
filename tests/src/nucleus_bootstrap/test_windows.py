"""Tests for the Windows bootstrap flow, with winget and PowerShell stubbed."""

import base64
import hashlib
import inspect
import os
import shutil
import sys
import threading
import time
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import cast

import pytest

from nucleus.core import cli as core_cli
from nucleus.core import jsonio, process, stream, sudo
from nucleus.core.cli import Parsed
from nucleus.core.jsonio import JSON
from nucleus_bootstrap import options, runner, versions, windows
from nucleus_bootstrap.console import BootstrapError
from nucleus_packages import pwsh_module

"""Public API of this test module (empty)."""
__all__ = ()

"""The checkout whose ``scripts/bootstrap.windows.env`` pins the real Windows set."""
_REPO_ROOT = Path(__file__).resolve().parents[3]

"""The GnuPG installer gnupg.org publishes, and the sha256 it publishes for it.

Transcribed 2026-12-13 from https://gnupg.org/download/integrity_check.html,
which also gives sha1 d326f1255be90eb297b076baa3fbbb240329e79f for the same file,
the value ScoopInstaller/Main's ``bucket/gpg.json`` carries. The directory
listing at https://gnupg.org/ftp/gcrypt/binary/ records 5804864 bytes for it.
"""
_PUBLISHED_GNUPG_INSTALLER = (
    "gnupg-w32-2.5.24_20260923.exe",
    "ea6f9dee2cccd83287432625b8b399173805add81d27067fcaf019c0c4da1ad8",
)

"""A representative Windows provision env file."""
_PROVISION_FILE = """# Windows provisioning pins.

NUCLEUS_7ZIP_VERSION=latest
NUCLEUS_DSC_VERSION=3.3.0
NUCLEUS_GNUPG_INSTALLER_DATE=20260923
NUCLEUS_GNUPG_INSTALLER_SHA256=ABC
NUCLEUS_GNUPG_VERSION=2.5.24
NUCLEUS_SOPS_VERSION=3.11.0
NUCLEUS_UV_VERSION=0.12.17
"""

"""A representative shared check-only env file."""
_CHECK_FILE = """# Shared check-only pins.

NUCLEUS_ACTIONLINT_VERSION=1.7.12
NUCLEUS_CHECK_JSONSCHEMA_VERSION=0.38.0
NUCLEUS_PWSH_VERSION=7.6.9.0
NUCLEUS_TREEFMT_VERSION=2.6.0
NUCLEUS_YAMLLINT_VERSION=1.37.1
"""


@pytest.fixture(autouse=True)
def _hide_the_ci_path_export(monkeypatch: pytest.MonkeyPatch) -> None:
    """Hide ``GITHUB_PATH`` so a run never inherits the CI's export request.

    WHY: GitHub Actions exports ``GITHUB_PATH`` on every runner, and a run that
    finds it names Windows-only tool directories. The export has its own test, so
    a run test that read the variable would test the runner instead.
    """
    monkeypatch.delenv("GITHUB_PATH", raising=False)


@pytest.fixture(autouse=True)
def _bootstrap_privilege_probes(monkeypatch: pytest.MonkeyPatch) -> None:
    """Run the Windows flow as a non-administrator with a console by default.

    WHY: the bootstrap flow only runs on Windows, and these tests run on every
    host; the package probes are what decide elevation and interaction, so the
    fixture pins them for the non-Windows test process.
    """
    monkeypatch.setattr(windows.privilege, "is_administrator", lambda: False)
    monkeypatch.setattr(windows.privilege, "has_console_window", lambda: True)


def _completed(
    status: int = 0, stdout: str = "", stderr: str = ""
) -> process.Completed:
    """Return a captured result with the given status and streams."""
    return process.Completed(argv=(), returncode=status, stdout=stdout, stderr=stderr)


def _child(verbose: bool = False) -> runner.Runner:
    """Return a bootstrap child runner bound to a hidden or verbose report."""
    return runner.runner(runner.report(verbose))


def _pinned(tmp_path: Path, installer_sha256: str = "ABC") -> versions.Versions:
    """Write the sample Windows env files and return their parsed pins."""
    text = _PROVISION_FILE.replace(
        "NUCLEUS_GNUPG_INSTALLER_SHA256=ABC",
        f"NUCLEUS_GNUPG_INSTALLER_SHA256={installer_sha256}",
    )
    (tmp_path / "bootstrap.windows.env").write_text(text, encoding="utf-8")
    (tmp_path / "bootstrap.check.env").write_text(_CHECK_FILE, encoding="utf-8")
    return versions.load(tmp_path, "windows")


def test_selected_dependencies_list_the_provision_tools_in_file_order(
    tmp_path: Path,
) -> None:
    """Every declared provision tool appears once, and uv carries no package."""
    pinned = _pinned(tmp_path)
    names = [
        dependency.name for dependency in windows.selected_dependencies(pinned, False)
    ]
    assert names == ["7zip", "dsc", "gnupg", "sops"]
    assert "uv" not in names


def test_selected_dependencies_add_the_check_tools_only_when_asked(
    tmp_path: Path,
) -> None:
    """The shared check file joins the run only under ``--with-check-deps``."""
    pinned = _pinned(tmp_path)
    names = [
        dependency.name for dependency in windows.selected_dependencies(pinned, True)
    ]
    assert names == [
        "7zip",
        "dsc",
        "gnupg",
        "sops",
        "actionlint",
        "check-jsonschema",
        "pwsh",
        "treefmt",
        "yamllint",
    ]


def test_real_env_pins_the_dsc_engine_at_the_lockfile_version() -> None:
    """Bootstrap provisions the same DSC engine version the apply pins."""
    pinned = versions.load(_REPO_ROOT / "scripts", "windows")
    assert "NUCLEUS_DSC_VERSION" in pinned.keys("provision")
    assert windows._WINGET_IDS["dsc"] == "Microsoft.DSC"
    lockfile = cast(
        "Mapping[str, JSON]",
        jsonio.read(_REPO_ROOT / "src" / "lockfiles" / "lockfile.json"),
    )
    winget = cast("Mapping[str, JSON]", lockfile["winget"])
    assert pinned.tool_version("dsc") == winget["Microsoft.DSC"]


def test_winget_passes_the_pinned_version(monkeypatch: pytest.MonkeyPatch) -> None:
    """A pinned tool installs with ``--version`` and the non-interactive flags."""
    calls: list[tuple[str, ...]] = []

    def fake_run(argv: tuple[str, ...], **options: object) -> process.Completed:
        """Record the winget invocation and succeed."""
        calls.append(argv)
        return _completed()

    monkeypatch.setattr(windows.stream, "run", fake_run)
    windows.install_winget_tool("Oven-sh.Bun", "1.4.4", run=_child())
    assert calls[0][:3] == ("winget", "install", "--accept-package-agreements")
    assert "--source" in calls[0]
    assert calls[0][-2:] == ("--version", "1.4.4")
    assert len(calls) == 1


def test_latest_omits_the_version_flag(monkeypatch: pytest.MonkeyPatch) -> None:
    """``latest`` installs the newest release with no ``--version``."""
    calls: list[tuple[str, ...]] = []
    monkeypatch.setattr(
        windows.stream,
        "run",
        lambda argv, **options: calls.append(argv) or _completed(),
    )
    windows.install_winget_tool("Oven-sh.Bun", "latest", run=_child())
    assert "--version" not in calls[0]


@pytest.mark.parametrize("status", [2316632107, -1978335189])
def test_no_applicable_upgrade_is_success(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], status: int
) -> None:
    """Already-current packages are accepted and do not install a second time.

    WHY both spellings: Windows reports the exit status unsigned (2316632107),
    and the signed spelling names the same 32 bits.
    """
    calls: list[tuple[str, ...]] = []
    monkeypatch.setattr(
        windows.stream,
        "run",
        lambda argv, **options: calls.append(argv) or _completed(status),
    )
    windows.install_winget_tool("Oven-sh.Bun", "1.4.4", run=_child())
    assert len(calls) == 1
    assert "already installed" in capsys.readouterr().out


def test_a_different_status_is_not_the_no_upgrade_code() -> None:
    """Only the no-applicable-upgrade code is tolerated, not a failure or a signal."""
    assert not windows._is_winget_no_applicable_upgrade(0)
    assert not windows._is_winget_no_applicable_upgrade(1)
    assert not windows._is_winget_no_applicable_upgrade(0x8A15000F)
    assert not windows._is_winget_no_applicable_upgrade(-15)


@pytest.mark.parametrize("status", [2316632107, -1978335189])
def test_the_no_upgrade_code_survives_either_sign(status: int) -> None:
    """The comparison reads the same 32 bits however the status is spelled."""
    assert windows._is_winget_no_applicable_upgrade(status)


def test_withdrawn_version_never_falls_back_to_latest(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """An exact pin WinGet cannot satisfy is a hard error, not a newer release.

    A silent latest would land a version the pin never named, and the pin is the
    only thing that decides which build a host runs.
    """
    calls: list[tuple[str, ...]] = []
    monkeypatch.setattr(
        windows.stream,
        "run",
        lambda argv, **options: calls.append(argv) or _completed(1),
    )
    with pytest.raises(BootstrapError):
        windows.install_winget_tool("Oven-sh.Bun", "1.0.0", run=_child())
    assert len(calls) == 1
    assert calls[0][-2:] == ("--version", "1.0.0")
    assert "version 1.0.0" in capsys.readouterr().err


def _seven_zip_at(tmp_path: Path) -> Path:
    """Create the 7-Zip program the unpacker expects and return it."""
    seven_zip = tmp_path / "ProgramFiles" / "7-Zip" / "7z.exe"
    seven_zip.parent.mkdir(parents=True)
    seven_zip.write_bytes(b"")
    return seven_zip


"""The name ``shutil.which("powershell")`` returns on Windows, where PATHEXT applies.

WHY pinned here: this host resolves the bare name and the child sees
``powershell``, while Windows appends the PATHEXT entry it found and the child
sees ``powershell.EXE``. Pinning the Windows spelling on every host keeps the
branch the runner failed on covered here instead of only on a Windows runner.
"""
_WINDOWS_POWERSHELL = "/Windows/System32/WindowsPowerShell/v1.0/powershell.EXE"


def _windows_powershell_named(monkeypatch: pytest.MonkeyPatch, name: str) -> None:
    """Make the elevation helpers resolve stock PowerShell under ``name``."""
    monkeypatch.setattr(windows, "_windows_powershell", lambda: name)


def _extraction_root(argv: tuple[str, ...]) -> Path:
    """Return the output directory a ``7z`` argument vector names."""
    return Path(next(argument[2:] for argument in argv if argument.startswith("-o")))


def _write_installer(payload: bytes) -> Callable[[str, Path], None]:
    """Return a download stub that writes the body the pin hashes."""

    def fake_download(url: str, destination: Path) -> None:
        """Write ``payload`` where the installer would have been downloaded."""
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(payload)

    return fake_download


def _gnupg_children(
    calls: list[tuple[str, ...]],
    environments: list[Mapping[str, str]],
    version: str = "gpg (GnuPG) 2.5.24",
) -> Callable[..., process.Completed]:
    """Return a child stub that unpacks, lands, and reports ``gpg --version``."""

    def fake_run(argv: tuple[str, ...], **options: object) -> process.Completed:
        """Fill the extraction root, copy it as the elevated step would, and answer."""
        calls.append(argv)
        # WHY the stem and the casefold: a bare name reaches ``shutil.which``
        # through PATHEXT on Windows, which returns it with the extension it
        # found, so ``powershell`` arrives as ``powershell.EXE`` and a
        # case-sensitive suffix test misses the child that lands the payload.
        program = Path(argv[0]).stem.casefold()
        if program == "7z":
            binary = _extraction_root(argv) / "bin"
            binary.mkdir(parents=True)
            (binary / "gpg.exe").write_bytes(b"gpg")
            (binary / "gpgconf.exe").write_bytes(b"")
            (binary.parent / "$PLUGINSDIR").mkdir()
            return _completed()
        if program == "powershell":
            # WHY the cast: the stub receives ``stream.run``'s keyword arguments
            # untyped, and this is the one the production call sets.
            env = cast("dict[str, str]", options["env"])
            environments.append(dict(env))
            shutil.copytree(
                env["NUCLEUS_GPG_STAGE"],
                env["NUCLEUS_GPG_DIR"],
                dirs_exist_ok=True,
            )
            return _completed()
        return _completed(stdout=version)

    return fake_run


def test_gnupg_present_at_the_pin_downloads_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A landed GnuPG that already reports the pin is the converged state."""
    program_files = tmp_path / "ProgramFiles"
    binary = program_files / "GnuPG" / "bin"
    binary.mkdir(parents=True)
    (binary / "gpg.exe").write_bytes(b"")
    monkeypatch.setenv("ProgramFiles", str(program_files))
    monkeypatch.setattr(
        windows.stream,
        "run",
        lambda argv, **options: _completed(stdout="gpg (GnuPG) 2.5.24"),
    )
    monkeypatch.setattr(
        windows, "_download", lambda url, destination: pytest.fail("downloaded")
    )
    assert (
        windows.install_gnupg(_pinned(tmp_path), run=_child(), force_admin=False)
        == binary / "gpg.exe"
    )


def test_gnupg_upper_case_pin_matches_the_digest_it_names(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A pin written in upper case accepts the download it hashes to.

    ``scripts/bootstrap.windows.env`` writes this pin in upper case while
    ``hashlib.sha256(...).hexdigest()`` yields lower case by definition, so a
    comparison that reads the spelling refuses the published installer itself.
    """
    payload = b"gnupg installer"
    pin = hashlib.sha256(payload).hexdigest().upper()
    monkeypatch.setenv("ProgramFiles", str(tmp_path / "ProgramFiles"))
    _seven_zip_at(tmp_path)
    _windows_powershell_named(monkeypatch, _WINDOWS_POWERSHELL)
    calls: list[tuple[str, ...]] = []
    monkeypatch.setattr(windows.stream, "run", _gnupg_children(calls, []))
    monkeypatch.setattr(windows, "_download", _write_installer(payload))
    windows.install_gnupg(_pinned(tmp_path, pin), run=_child(), force_admin=False)
    captured = capsys.readouterr()
    assert "GnuPG installer hash mismatch" not in captured.err
    assert "Downloading GnuPG 2.5.24" in captured.out
    assert calls[0][1:3] == ("x", "-y")


def test_gnupg_unpacks_the_payload_and_extends_the_machine_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The landed tree carries Scoop's two markers, and its bin reaches machine PATH.

    The markers are the ones ScoopInstaller/Main's ``gpg`` package writes for the
    same file: an empty ``bin/gpgconf.ctl`` marks the tree portable, and
    ``gpg2.exe`` stays for callers that ask by that name. ``$PLUGINSDIR`` is NSIS
    scratch space and never lands.
    """
    payload = b"gnupg installer"
    pin = hashlib.sha256(payload).hexdigest()
    program_files = tmp_path / "ProgramFiles"
    monkeypatch.setenv("ProgramFiles", str(program_files))
    seven_zip = _seven_zip_at(tmp_path)
    _windows_powershell_named(monkeypatch, _WINDOWS_POWERSHELL)
    calls: list[tuple[str, ...]] = []
    environments: list[Mapping[str, str]] = []
    monkeypatch.setattr(windows.stream, "run", _gnupg_children(calls, environments))
    monkeypatch.setattr(windows, "_download", _write_installer(payload))
    windows.install_gnupg(_pinned(tmp_path, pin), run=_child(), force_admin=False)
    install_dir = program_files / "GnuPG"
    assert calls[0][0] == str(seven_zip)
    assert calls[0][1:3] == ("x", "-y")
    assert calls[0][3].startswith("-o")
    assert calls[0][4].endswith("gnupg-w32-2.5.24_20260923.exe")
    assert (install_dir / "bin" / "gpgconf.ctl").read_bytes() == b""
    assert (install_dir / "bin" / "gpg2.exe").read_bytes() == b"gpg"
    assert not (install_dir / "$PLUGINSDIR").exists()
    assert environments[0]["NUCLEUS_GPG_BIN"] == str(install_dir / "bin")
    assert environments[0]["NUCLEUS_ELEVATED_PWSH"] == _WINDOWS_POWERSHELL
    step = base64.b64decode(environments[0]["NUCLEUS_ELEVATED_ENCODED"]).decode(
        "utf-16-le"
    )
    assert "Copy-Item" in step
    assert "[Environment]::GetEnvironmentVariable('Path', 'Machine')" in step
    assert "SetEnvironmentVariable('Path'," in step.replace("\n    ", "")


def test_gnupg_install_succeeds_only_when_gpg_reports_the_pin(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A landed payload whose gpg reports another version is a failed install."""
    payload = b"gnupg installer"
    pin = hashlib.sha256(payload).hexdigest()
    program_files = tmp_path / "ProgramFiles"
    monkeypatch.setenv("ProgramFiles", str(program_files))
    _seven_zip_at(tmp_path)
    _windows_powershell_named(monkeypatch, _WINDOWS_POWERSHELL)
    monkeypatch.setattr(
        windows.stream,
        "run",
        _gnupg_children([], [], version="gpg (GnuPG) 2.5.23"),
    )
    monkeypatch.setattr(windows, "_download", _write_installer(payload))
    with pytest.raises(BootstrapError):
        windows.install_gnupg(_pinned(tmp_path, pin), run=_child(), force_admin=False)
    message = capsys.readouterr().err
    assert str(program_files / "GnuPG" / "bin" / "gpg.exe") in message
    assert "2.5.24" in message
    # WHY the landed file: a payload that never landed makes the same message, so
    # the assertion above would hold without the child that reports the version.
    assert (program_files / "GnuPG" / "bin" / "gpg.exe").is_file()


def test_gnupg_unpack_failure_aborts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A 7-Zip that cannot read the installer aborts before anything is landed."""
    payload = b"gnupg installer"
    pin = hashlib.sha256(payload).hexdigest()
    monkeypatch.setenv("ProgramFiles", str(tmp_path / "ProgramFiles"))
    _seven_zip_at(tmp_path)
    monkeypatch.setattr(
        windows.stream,
        "run",
        lambda argv, **options: _completed(1),
    )
    monkeypatch.setattr(windows, "_download", _write_installer(payload))
    with pytest.raises(BootstrapError):
        windows.install_gnupg(_pinned(tmp_path, pin), run=_child(), force_admin=False)
    message = capsys.readouterr().err
    assert "7-Zip could not unpack gnupg-w32-2.5.24_20260923.exe" in message


def test_gnupg_digest_mismatch_aborts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A downloaded installer whose digest differs never executes."""
    monkeypatch.setenv("ProgramFiles", str(tmp_path / "ProgramFiles"))
    monkeypatch.setattr(
        windows.stream,
        "run",
        lambda argv, **options: _completed(stdout=""),
    )

    def fake_download(url: str, destination: Path) -> None:
        """Write an installer body the digest check will reject."""
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(b"other")

    monkeypatch.setattr(windows, "_download", fake_download)
    with pytest.raises(BootstrapError):
        windows.install_gnupg(_pinned(tmp_path), run=_child(), force_admin=False)
    message = capsys.readouterr().err
    assert "GnuPG installer hash mismatch" in message
    assert "expected ABC" in message
    assert hashlib.sha256(b"other").hexdigest() in message


def test_gnupg_pin_names_the_published_installer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The pinned installer is the build gnupg.org publishes a digest for.

    The download is stubbed, so this compares the real ``scripts/bootstrap.windows.env``
    pins against the publisher's record without a network call: a stale build,
    or a digest taken from anywhere but that record, fails here.
    """
    pinned = versions.load(_REPO_ROOT / "scripts", "windows")
    monkeypatch.setenv("ProgramFiles", str(tmp_path / "ProgramFiles"))
    monkeypatch.setattr(
        windows.stream, "run", lambda argv, **options: _completed(stdout="")
    )
    requested: list[str] = []

    def fake_urlretrieve(url: str, filename: str | Path) -> None:
        """Record the requested URL and abandon the download."""
        requested.append(url)
        raise OSError("offline")

    monkeypatch.setattr(windows.urllib.request, "urlretrieve", fake_urlretrieve)
    with pytest.raises(BootstrapError):
        windows.install_gnupg(pinned, run=_child(), force_admin=False)
    assert len(requested) == 1
    published_name, published_sha256 = _PUBLISHED_GNUPG_INSTALLER
    assert requested[0].rsplit("/", 1)[-1] == published_name
    pinned_sha256 = pinned.required("NUCLEUS_GNUPG_INSTALLER_SHA256").lower()
    assert pinned_sha256 == published_sha256


def test_uv_tool_spec_pins_a_version(monkeypatch: pytest.MonkeyPatch) -> None:
    """A version becomes ``name==version``; ``latest`` stays bare."""
    calls: list[tuple[str, ...]] = []
    monkeypatch.setattr(windows.shutil, "which", lambda name: "/bin/uv")
    monkeypatch.setattr(
        windows.stream,
        "run",
        lambda argv, **options: calls.append(argv) or _completed(),
    )
    windows._install_uv_tool("yamllint", "1.37.1", run=_child())
    windows._install_uv_tool("yamllint", "latest", run=_child())
    assert calls[0][-1] == "yamllint==1.37.1"
    assert calls[1][-1] == "yamllint"


def test_github_path_gets_the_tool_directories(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Existing tool directories are exported for the checks that follow.

    WHY no harness venv: that environment belongs to apply, so a bootstrap step
    that exported it would point later checks at a directory nothing created.
    """
    local = tmp_path / "LocalAppData"
    (local / "Microsoft" / "WinGet" / "Links").mkdir(parents=True)
    (local / "uv").mkdir()
    monkeypatch.setenv("LOCALAPPDATA", str(local))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    target = tmp_path / "github_path"
    monkeypatch.setenv("GITHUB_PATH", str(target))
    windows._export_github_path()
    lines = target.read_text(encoding="utf-8").splitlines()
    assert any(line.endswith(("WinGet/Links", r"WinGet\Links")) for line in lines)
    assert any(line.endswith("uv") for line in lines)
    assert all("scripts" not in line.casefold() for line in lines)


def test_github_path_requires_localappdata(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A requested GitHub path export fails without LOCALAPPDATA and writes nothing."""
    target = tmp_path / "github_path"
    monkeypatch.setenv("GITHUB_PATH", str(target))
    monkeypatch.delenv("LOCALAPPDATA", raising=False)
    with pytest.raises(BootstrapError) as raised:
        windows._export_github_path()
    assert "LOCALAPPDATA" in str(raised.value)
    assert not target.exists()


"""The directory ``_refresh_path`` prepends once the registry values are merged."""
_LOCAL_BIN = str(Path.home() / ".local" / "bin")


def _registry_read_returns(monkeypatch: pytest.MonkeyPatch, value: str) -> None:
    """Make ``_refresh_path``'s PowerShell child report the registry ``Path``."""
    monkeypatch.setattr(
        windows.stream,
        "run",
        lambda argv, **options: _completed(stdout=value),
    )
    _windows_powershell_named(monkeypatch, _WINDOWS_POWERSHELL)


def test_refresh_path_keeps_inherited_entries_and_appends_registry(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The process ``PATH`` keeps its order, with absent registry entries last.

    WHY the exact list: GitHub Actions supplies uv from ``C:/hostedtoolcache``,
    which is in the process ``PATH`` and never in the registry, so a refresh that
    replaced the process value with the registry's alone lost it and later checks
    failed. The registry value repeats the inherited Windows entry and ends with
    its separator; the inherited spelling has to keep its place, and that
    trailing separator must not append an empty entry.

    WHY host-shaped paths: this host separates ``PATH`` with a colon, which a
    drive letter also contains, so a literal ``C:/Windows`` entry cannot be
    re-read here. The merge rule is about order and case, not path syntax, and a
    Windows runner exercises the drive letters.
    """
    inherited = [
        _LOCAL_BIN,
        "/hostedtoolcache/windows/uv/0.11.0/x86_64",
        "/Windows",
        "/Windows/System32",
    ]
    monkeypatch.setenv("PATH", os.pathsep.join(inherited))
    _registry_read_returns(
        monkeypatch,
        "/Windows;/Program Files/GnuPG/bin;",
    )
    windows._refresh_path(run=_child())
    assert os.environ["PATH"].split(os.pathsep) == [
        *inherited,
        "/Program Files/GnuPG/bin",
    ]


def test_refresh_path_keeps_one_entry_when_only_the_case_differs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A registry spelling that differs only in case does not duplicate an entry.

    WHY: Windows paths compare case-insensitively, and WinGet writes values whose
    case need not match the spelling the process inherited.
    """
    inherited = [_LOCAL_BIN, "/Windows", "/Windows/System32"]
    monkeypatch.setenv("PATH", os.pathsep.join(inherited))
    _registry_read_returns(
        monkeypatch,
        "/windows;/Program Files/GnuPG/bin",
    )
    windows._refresh_path(run=_child())
    assert os.environ["PATH"].split(os.pathsep) == [
        *inherited,
        "/Program Files/GnuPG/bin",
    ]


def test_refresh_path_raises_when_the_registry_read_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A failed registry read ends the run instead of keeping a partial ``PATH``."""
    inherited = os.pathsep.join((_LOCAL_BIN, "/Windows"))
    monkeypatch.setenv("PATH", inherited)
    monkeypatch.setattr(
        windows.stream,
        "run",
        lambda argv, **options: _completed(status=1, stderr="powershell failed"),
    )
    _windows_powershell_named(monkeypatch, _WINDOWS_POWERSHELL)
    with pytest.raises(BootstrapError) as raised:
        windows._refresh_path(run=_child())
    assert raised.value.reported is True
    assert os.environ["PATH"] == inherited


def test_refresh_path_runs_stock_powershell_not_pwsh(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The registry read uses PowerShell 5.1, which is the only shell a fresh host has."""
    # WHY the explicit PATH: the refresh prepends ``_LOCAL_BIN``, and naming the
    # inherited value is what lets monkeypatch put it back afterwards.
    monkeypatch.setenv("PATH", os.pathsep.join((_LOCAL_BIN, "/Windows")))
    calls: list[tuple[str, ...]] = []
    monkeypatch.setattr(
        windows.stream,
        "run",
        lambda argv, **options: calls.append(argv) or _completed(),
    )
    _windows_powershell_named(monkeypatch, _WINDOWS_POWERSHELL)
    windows._refresh_path(run=_child())
    assert calls[0][0] == _WINDOWS_POWERSHELL


def test_windows_bootstrap_streams_child(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A Windows tool install streams its marker and error before exit."""
    ready = tmp_path / "ready"
    gate = tmp_path / "gate"
    script = (
        "import pathlib, sys, time\n"
        'print("windows-marker", flush=True)\n'
        f"pathlib.Path({str(ready)!r}).touch()\n"
        f"while not pathlib.Path({str(gate)!r}).exists():\n"
        "    time.sleep(0.02)\n"
        'print("windows-error", file=sys.stderr, flush=True)\n'
        "raise SystemExit(0)\n"
    )
    observed: list[tuple[tuple[str, ...], dict[str, object]]] = []
    real_run = stream.run

    def fake_run(command, **options):
        """Run the tool install through a real child process."""
        observed.append((tuple(command), dict(options)))
        forwarded = dict(options)
        forwarded["shown_argv"] = tuple(command)
        return real_run((sys.executable, "-c", script), **forwarded)

    monkeypatch.setattr(windows.shutil, "which", lambda name: "/usr/bin/" + name)
    monkeypatch.setattr(windows.stream, "run", fake_run)
    monkeypatch.setenv("NUCLEUS_TEST_SECRET", "must-not-appear")
    errors: list[BaseException] = []

    def install() -> None:
        """Run the uv tool install and record any exception."""
        try:
            windows._install_uv_tool("yamllint", "1.37.1", run=_child(True))
        except BaseException as error:  # noqa: BLE001 -- asserted below
            errors.append(error)

    thread = threading.Thread(target=install)
    thread.start()
    output = ""
    error = ""
    deadline = time.monotonic() + 5
    try:
        while time.monotonic() < deadline:
            captured = capsys.readouterr()
            output += captured.out
            error += captured.err
            if ready.exists() and "windows-marker" in output:
                break
            time.sleep(0.02)
        assert thread.is_alive()
        assert ready.exists()
        assert "windows-marker" in output
        assert "bootstrap: running uv tool install yamllint==1.37.1" in error
        gate.write_text("release", encoding="utf-8")
    finally:
        if thread.is_alive():
            gate.write_text("release", encoding="utf-8")
        thread.join(timeout=5)
    captured = capsys.readouterr()
    output += captured.out
    error += captured.err
    assert not thread.is_alive()
    assert errors == []
    assert "bootstrap: windows-marker" in output
    assert "bootstrap: windows-error" in error
    assert observed
    assert all(options["display"] is stream.Display.LIVE for _, options in observed)
    assert all(options["label"] == "bootstrap" for _, options in observed)
    assert all(options["stage"] == "deps" for _, options in observed)
    assert all(isinstance(options["report"], stream.Report) for _, options in observed)
    assert "must-not-appear" not in output
    assert "must-not-appear" not in error


def _binaries(tmp_path: Path, names: tuple[str, ...]) -> Path:
    """Create one executable file per name and return their directory."""
    directory = tmp_path / "bin"
    directory.mkdir(exist_ok=True)
    for name in names:
        (directory / name).write_bytes(b"")
    return directory


def _options(with_check_deps: bool = False, verbose: bool = False) -> options.Options:
    """Return bootstrap options for a run with the check and verbosity flags."""
    return options.Options(
        with_check_deps=with_check_deps,
        force_admin=False,
        apply_arguments=None,
        verbose=verbose,
    )


def test_run_reports_one_ready_line_per_provisioned_dependency(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A converged host prints one line per default tool and installs nothing."""
    binaries = _binaries(tmp_path, ("7z", "dsc", "gpg", "sops", "winget", "powershell"))
    monkeypatch.setattr(windows.shutil, "which", lambda name: str(binaries / name))
    monkeypatch.setattr(
        windows.stream,
        "run",
        lambda *_args, **_options: _completed(stdout="tool 99.0.0\n"),
    )
    installed: list[str] = []
    monkeypatch.setattr(
        windows, "install_winget_tool", lambda *a, **k: installed.append("winget")
    )
    monkeypatch.setattr(
        windows, "install_gnupg", lambda *a, **k: installed.append("gnupg")
    )
    modules: list[Path] = []
    monkeypatch.setattr(
        windows, "provision_pwsh_modules", lambda root, **_: modules.append(root)
    )
    assert windows.run(tmp_path, _options(), _pinned(tmp_path)) == 0
    out = capsys.readouterr().out
    for name in ("7zip", "dsc", "gnupg", "sops"):
        assert f"bootstrap: {name} 99.0.0 ready at" in out
    assert "newer than required latest" not in out
    assert installed == []
    assert modules == []
    assert (
        "bootstrap: dependencies ready. Run 'uv run --locked scripts/apply.py' "
        "to configure this host."
    ) in out


def test_run_collects_every_missing_prerequisite_then_stops(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """WinGet and PowerShell 5.1 are prerequisites; a host missing both hears both."""
    monkeypatch.setattr(windows.shutil, "which", lambda name: None)
    with pytest.raises(BootstrapError):
        windows.run(tmp_path, _options(), _pinned(tmp_path))
    err = capsys.readouterr().err
    assert "winget is required" in err
    assert "Windows PowerShell 5.1 is required" in err
    assert "bootstrap stopped after 2 problems" in err


def test_run_installs_a_missing_tool_between_its_two_lines(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A missing tool prints its before line, installs once, and verifies after."""
    binaries = _binaries(tmp_path, ("7z", "dsc", "gpg", "winget", "powershell"))
    present: set[str] = set()

    def fake_which(name: str) -> str | None:
        """Report sops only once ``winget`` installed it."""
        if name == "sops":
            return str(binaries / "sops") if "sops" in present else None
        return str(binaries / name)

    def fake_winget(identifier: str, version: str, **_options: object) -> None:
        """Record the install and create the sops shim WinGet would land."""
        assert (identifier, version) == ("SecretsOPerationS.SOPS", "3.11.0")
        (binaries / "sops").write_bytes(b"")
        present.add("sops")

    monkeypatch.setattr(windows.shutil, "which", fake_which)
    monkeypatch.setattr(
        windows.stream,
        "run",
        lambda *_args, **_options: _completed(stdout="sops 3.11.0\n"),
    )
    monkeypatch.setattr(windows, "install_winget_tool", fake_winget)
    monkeypatch.setattr(windows, "_refresh_path", lambda **_: None)
    assert windows.run(tmp_path, _options(), _pinned(tmp_path)) == 0
    out = capsys.readouterr().out
    assert "bootstrap: sops 3.11.0 missing; installing" in out
    assert f"bootstrap: sops 3.11.0 installed at {binaries / 'sops'}" in out
    assert out.count("missing; installing") == 1


def test_run_reinstalls_a_tool_older_than_its_pin(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A present version below the pin installs the pin and says why."""
    binaries = _binaries(tmp_path, ("7z", "dsc", "gpg", "sops", "winget", "powershell"))
    monkeypatch.setattr(windows.shutil, "which", lambda name: str(binaries / name))
    installs: list[str] = []
    monkeypatch.setattr(
        windows, "install_winget_tool", lambda *a, **k: installs.append(a[0])
    )

    def fake_run(argv: tuple[str, ...], **_options: object) -> process.Completed:
        """Report the old sops before the install and the pinned one after it."""
        if "sops" not in str(argv[0]):
            return _completed(stdout="tool 99.0.0\n")
        version = "3.11.0" if installs else "3.9.0"
        return _completed(stdout=f"sops {version}\n")

    monkeypatch.setattr(windows.stream, "run", fake_run)
    monkeypatch.setattr(windows, "_refresh_path", lambda **_: None)
    assert windows.run(tmp_path, _options(), _pinned(tmp_path)) == 0
    out = capsys.readouterr().out
    assert "bootstrap: sops 3.9.0 at" in out
    assert "older than required 3.11.0, installing" in out
    assert installs == ["SecretsOPerationS.SOPS"]


def test_run_verifies_gnupg_at_the_installed_path_despite_git_on_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Git's bundled gpg earlier on PATH cannot shadow the GnuPG just installed.

    WHY: the elevated payload step appends GnuPG to the machine Path, behind any
    Git entry, so a post-install lookup through ``which`` finds Git's older gpg
    and rejects the install bootstrap just performed.
    """
    binaries = _binaries(tmp_path, ("7z", "dsc", "sops", "winget", "powershell"))
    git_gpg = tmp_path / "Git" / "usr" / "bin" / "gpg.EXE"
    git_gpg.parent.mkdir(parents=True)
    git_gpg.write_bytes(b"")
    installed = tmp_path / "ProgramFiles" / "GnuPG" / "bin" / "gpg.exe"
    installed.parent.mkdir(parents=True)
    installed.write_bytes(b"")

    def fake_which(name: str) -> str | None:
        """Resolve gpg to Git's bundled copy and other tools to fake binaries."""
        if name == "gpg":
            return str(git_gpg)
        return str(binaries / name)

    def fake_run(argv: tuple[str, ...], **_options: object) -> process.Completed:
        """Report Git's old gpg and the installed GnuPG at their paths."""
        if argv[0] == str(git_gpg):
            return _completed(stdout="gpg (GnuPG) 2.4.9\n")
        if argv[0] == str(installed):
            return _completed(stdout="gpg (GnuPG) 2.5.24\n")
        return _completed(stdout="tool 99.0.0\n")

    monkeypatch.setattr(windows.shutil, "which", fake_which)
    monkeypatch.setattr(windows.stream, "run", fake_run)
    monkeypatch.setattr(windows, "install_gnupg", lambda pinned, **_: installed)
    monkeypatch.setattr(windows, "_refresh_path", lambda **_: None)
    assert windows.run(tmp_path, _options(), _pinned(tmp_path)) == 0
    out = capsys.readouterr().out
    assert (
        f"bootstrap: gnupg 2.4.9 at {git_gpg}; older than required 2.5.24, installing"
        in out
    )
    assert f"bootstrap: gnupg 2.5.24 installed at {installed}" in out


def test_run_marks_the_posix_only_check_pin_without_installing_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """treefmt is a shared pin with no Windows package, so one line says so."""
    names = (
        "7z",
        "dsc",
        "gpg",
        "sops",
        "winget",
        "powershell",
        "actionlint",
        "check-jsonschema",
        "pwsh",
        "yamllint",
    )
    binaries = _binaries(tmp_path, names)
    monkeypatch.setattr(windows.shutil, "which", lambda name: str(binaries / name))
    monkeypatch.setattr(
        windows.stream,
        "run",
        lambda *_args, **_options: _completed(stdout="tool 99.0.0\n"),
    )
    installs: list[str] = []
    monkeypatch.setattr(
        windows,
        "install_winget_tool",
        lambda identifier, version, **_options: installs.append(identifier),
    )
    monkeypatch.setattr(windows, "provision_pwsh_modules", lambda root, **_: None)
    assert windows.run(tmp_path, _options(True), _pinned(tmp_path)) == 0
    out = capsys.readouterr().out
    assert "bootstrap: treefmt is POSIX-only; Windows checks do not use it." in out
    assert installs == []
    assert "treefmt" not in "\n".join(
        line for line in out.splitlines() if "ready at" in line
    )


def test_run_hands_apply_to_the_shared_launcher(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """``bootstrap apply`` runs the Python launcher and propagates its status."""
    binaries = _binaries(tmp_path, ("7z", "dsc", "gpg", "sops", "winget", "powershell"))
    monkeypatch.setattr(windows.shutil, "which", lambda name: str(binaries / name))
    monkeypatch.setattr(
        windows.stream,
        "run",
        lambda *_args, **_options: _completed(stdout="tool 99.0.0\n"),
    )
    calls: list[tuple[Path, tuple[str, ...]]] = []
    monkeypatch.setattr(
        windows,
        "handoff",
        type(
            "Handoff",
            (),
            {"run": staticmethod(lambda root, args: calls.append((root, args)) or 7)},
        ),
    )
    chosen = options.Options(
        with_check_deps=False,
        force_admin=False,
        apply_arguments=("--no-ai-sync",),
    )
    assert windows.run(tmp_path, chosen, _pinned(tmp_path)) == 7
    assert calls == [(tmp_path, ("--no-ai-sync",))]
    assert "dependencies ready" not in capsys.readouterr().out


def test_pwsh_modules_install_a_missing_pin_with_central_privilege(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A missing module installs through the four-token verb with no privilege input."""
    lockfile = tmp_path / "src" / "lockfiles" / "lockfile.json"
    lockfile.parent.mkdir(parents=True)
    lockfile.write_text('{"psgallery": {"Pester": "5.7.1"}}', encoding="utf-8")
    monkeypatch.setattr(
        windows.shutil,
        "which",
        lambda name: "/PowerShell/pwsh" if name == "pwsh" else None,
    )
    installed: list[tuple[str, ...]] = []

    def fake_run(argv: tuple[str, ...], **_options: object) -> process.Completed:
        """Answer the listing, adding Pester once it is installed."""
        rows = "Pester|5.7.1|/Modules/Pester\n" if installed else ""
        return _completed(stdout=rows)

    runners: list[pwsh_module.InstallRunner] = []

    def fake_install(parsed: Parsed, *, run: pwsh_module.InstallRunner) -> int:
        """Record the verb's positionals and the runner, then report success."""
        runners.append(run)
        installed.append(
            (
                core_cli.value(parsed, "pwsh"),
                core_cli.value(parsed, "module"),
                core_cli.value(parsed, "version"),
            )
        )
        return 0

    monkeypatch.setattr(windows.stream, "run", fake_run)
    monkeypatch.setattr(pwsh_module, "run", fake_install)
    child = _child()
    windows.provision_pwsh_modules(tmp_path, run=child)
    out = capsys.readouterr().out
    assert installed == [("/PowerShell/pwsh", "Pester", "5.7.1")]
    assert runners == [child]
    assert "bootstrap: Pester 5.7.1 missing; installing" in out
    assert f"bootstrap: Pester 5.7.1 installed at {Path('/Modules/Pester')}" in out


@pytest.mark.parametrize(("verbose", "visible"), ((False, False), (True, True)))
def test_pwsh_module_install_child_follows_bootstrap_verbose(
    verbose: bool,
    visible: bool,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The module install child stays hidden by default and streams when verbose."""
    lockfile = tmp_path / "src" / "lockfiles" / "lockfile.json"
    lockfile.parent.mkdir(parents=True)
    lockfile.write_text('{"psgallery": {"Pester": "5.7.1"}}', encoding="utf-8")
    pwsh = tmp_path / "pwsh"
    pwsh.write_text("", encoding="utf-8")
    pwsh.chmod(0o755)
    monkeypatch.setattr(
        windows.shutil, "which", lambda name: str(pwsh) if name == "pwsh" else None
    )
    real_run = windows.stream.run
    script = "print('module-install-marker', flush=True)\n"
    installs: list[dict[str, object]] = []

    def fake_run(command, **options):
        """Answer module listings and route the installer through a Python child."""
        program = command[command.index("-Command") + 1]
        if program == windows.status.MODULE_LISTING_COMMAND:
            rows = f"Pester|5.7.1|{tmp_path / 'Pester'}\n" if installs else ""
            return _completed(stdout=rows)
        installs.append(options)
        return real_run((sys.executable, "-c", script), **options)

    monkeypatch.setattr(windows.stream, "run", fake_run)
    windows.provision_pwsh_modules(tmp_path, run=_child(verbose))
    assert len(installs) == 1
    install_options = installs[0]
    assert install_options["display"] is stream.Display.LIVE
    assert install_options["label"] == "install-pwsh-module"
    assert install_options["stage"] == "deps"
    report = install_options["report"]
    assert isinstance(report, stream.Report)
    assert report.shows("deps") is verbose
    assert report.log_path is None
    captured = capsys.readouterr()
    combined = captured.out + captured.err
    if visible:
        assert "install-pwsh-module: running" in captured.err
        assert "install-pwsh-module: module-install-marker" in combined
    else:
        assert "install-pwsh-module: running" not in combined
        assert "module-install-marker" not in combined


def test_pwsh_module_listing_failure_fails_the_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A failed listing is a named error, never a silent success with no install."""
    lockfile = tmp_path / "src" / "lockfiles" / "lockfile.json"
    lockfile.parent.mkdir(parents=True)
    lockfile.write_text('{"psgallery": {"Pester": "5.7.1"}}', encoding="utf-8")
    monkeypatch.setattr(
        windows.shutil,
        "which",
        lambda name: "/PowerShell/pwsh" if name == "pwsh" else None,
    )
    calls: list[tuple[str, ...]] = []

    def fake_run(argv: tuple[str, ...], **_options: object) -> process.Completed:
        """Fail the listing and record that nothing else ran."""
        calls.append(argv)
        return _completed(status=2, stderr="boom")

    monkeypatch.setattr(windows.stream, "run", fake_run)
    with pytest.raises(BootstrapError):
        windows.provision_pwsh_modules(tmp_path, run=_child())
    assert "failed to list the PowerShell modules" in capsys.readouterr().err
    assert len(calls) == 1


def test_pwsh_module_provisioning_without_pwsh_is_a_hard_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """No ``pwsh`` means the pinned modules cannot converge, which is an error."""
    monkeypatch.setattr(windows.shutil, "which", lambda name: None)
    with pytest.raises(BootstrapError):
        windows.provision_pwsh_modules(tmp_path, run=_child())
    assert "pwsh is required" in capsys.readouterr().err


def test_windows_bootstrap_hides_child_success_by_default(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A hidden Windows child success emits no child chatter."""
    script = "print('windows-marker', flush=True)\nprint('windows-error', flush=True)\n"
    real_run = stream.run

    def fake_run(command, **options):
        """Run the tool install through a hidden real Python child."""
        return real_run((sys.executable, "-c", script), **options)

    monkeypatch.setattr(windows.shutil, "which", lambda name: "/usr/bin/" + name)
    monkeypatch.setattr(windows.stream, "run", fake_run)
    windows._install_uv_tool("yamllint", "1.37.1", run=_child())
    captured = capsys.readouterr()
    combined = captured.out + captured.err
    assert "windows-marker" not in combined
    assert "windows-error" not in combined


@pytest.mark.parametrize(("verbose", "visible"), ((False, False), (True, True)))
def test_run_probe_output_follows_verbose(
    verbose: bool,
    visible: bool,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Hidden Windows probes keep status lines while verbose streams child output."""
    binaries = _binaries(tmp_path, ("7z", "dsc", "gpg", "sops", "winget", "powershell"))
    monkeypatch.setattr(windows.shutil, "which", lambda name: str(binaries / name))
    script = (
        "import sys\n"
        "print('probe-marker', flush=True)\n"
        "print('probe-stderr', file=sys.stderr, flush=True)\n"
        "print('tool 99.0.0', flush=True)\n"
    )
    real_run = stream.run

    def fake_run(command, **options):
        """Route every probe through a Python child that reports a version."""
        return real_run((sys.executable, "-c", script), **options)

    monkeypatch.setattr(windows.stream, "run", fake_run)
    assert windows.run(tmp_path, _options(verbose=verbose), _pinned(tmp_path)) == 0
    captured = capsys.readouterr()
    combined = captured.out + captured.err
    assert "bootstrap: sops 99.0.0 ready at" in captured.out
    if visible:
        assert "bootstrap: running" in captured.err
        assert "bootstrap: probe-marker" in combined
        assert "bootstrap: probe-stderr" in combined
    else:
        assert "bootstrap: running" not in captured.err
        assert "probe-marker" not in combined
        assert "probe-stderr" not in combined


def test_installer_requires_keyword_only_run() -> None:
    """The Windows installer helper takes ``run`` by keyword only."""
    parameter = inspect.signature(windows._installer).parameters["run"]
    assert parameter.kind is inspect.Parameter.KEYWORD_ONLY


def test_converge_requires_keyword_only_run() -> None:
    """The Windows converge helper takes ``run`` by keyword only."""
    parameter = inspect.signature(windows._converge).parameters["run"]
    assert parameter.kind is inspect.Parameter.KEYWORD_ONLY


def test_force_admin_elevated_gnupg_installs_payload_directly(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An elevated ``--force-admin`` run lands the payload without ``RunAs``."""
    payload = b"gnupg installer"
    pin = hashlib.sha256(payload).hexdigest()
    monkeypatch.setenv("ProgramFiles", str(tmp_path / "ProgramFiles"))
    _seven_zip_at(tmp_path)
    _windows_powershell_named(monkeypatch, _WINDOWS_POWERSHELL)
    monkeypatch.setattr(windows.privilege, "is_administrator", lambda: True)
    calls: list[tuple[str, ...]] = []
    monkeypatch.setattr(windows.stream, "run", _gnupg_children(calls, []))
    monkeypatch.setattr(windows, "_download", _write_installer(payload))
    windows.install_gnupg(_pinned(tmp_path, pin), run=_child(), force_admin=True)
    powershell = [
        call for call in calls if Path(call[0]).stem.casefold() == "powershell"
    ]
    assert len(powershell) == 1
    assert powershell[0][:2] == (_WINDOWS_POWERSHELL, "-NoProfile")
    assert "-EncodedCommand" in powershell[0]
    assert all(
        "Start-Process" not in argument and "RunAs" not in argument
        for argument in powershell[0]
    )


def test_interactive_nonadmin_gnupg_uses_the_uac_launch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A normal interactive non-admin still launches the payload through UAC."""
    monkeypatch.delenv(sudo.NONINTERACTIVE_ENV, raising=False)
    payload = b"gnupg installer"
    pin = hashlib.sha256(payload).hexdigest()
    monkeypatch.setenv("ProgramFiles", str(tmp_path / "ProgramFiles"))
    _seven_zip_at(tmp_path)
    _windows_powershell_named(monkeypatch, _WINDOWS_POWERSHELL)
    calls: list[tuple[str, ...]] = []
    monkeypatch.setattr(windows.stream, "run", _gnupg_children(calls, []))
    monkeypatch.setattr(windows, "_download", _write_installer(payload))
    windows.install_gnupg(_pinned(tmp_path, pin), run=_child(), force_admin=False)
    launches = [call for call in calls if "Start-Process" in " ".join(call)]
    assert len(launches) == 1
    assert "-Verb RunAs" in launches[0][-1]


@pytest.mark.parametrize("refusal", ("strict", "consoleless"))
def test_gnupg_elevation_refuses_before_runas(
    refusal: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Strict or consoleless non-admin runs fail clearly before ``RunAs``."""
    if refusal == "strict":
        monkeypatch.setenv(sudo.NONINTERACTIVE_ENV, "1")
        monkeypatch.setattr(windows.privilege, "has_console_window", lambda: True)
    else:
        monkeypatch.delenv(sudo.NONINTERACTIVE_ENV, raising=False)
        monkeypatch.setattr(windows.privilege, "has_console_window", lambda: False)
    payload = b"gnupg installer"
    pin = hashlib.sha256(payload).hexdigest()
    monkeypatch.setenv("ProgramFiles", str(tmp_path / "ProgramFiles"))
    _seven_zip_at(tmp_path)
    _windows_powershell_named(monkeypatch, _WINDOWS_POWERSHELL)
    calls: list[tuple[str, ...]] = []
    monkeypatch.setattr(windows.stream, "run", _gnupg_children(calls, []))
    monkeypatch.setattr(windows, "_download", _write_installer(payload))
    with pytest.raises(BootstrapError):
        windows.install_gnupg(_pinned(tmp_path, pin), run=_child(), force_admin=False)
    err = capsys.readouterr().err
    assert "interactive console" in err
    assert "Administrator" in err
    assert "--force-admin" in err
    assert all("Start-Process" not in " ".join(call) for call in calls)


def test_run_passes_force_admin_to_the_gnupg_installer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The run hands its ``--force-admin`` flag to the GnuPG payload installer."""
    binaries = _binaries(tmp_path, ("7z", "dsc", "sops", "winget", "powershell"))
    monkeypatch.setattr(
        windows.shutil,
        "which",
        lambda name: str(binaries / name) if (binaries / name).exists() else None,
    )
    monkeypatch.setattr(
        windows.stream,
        "run",
        lambda *_args, **_options: _completed(stdout="tool 99.0.0\n"),
    )
    monkeypatch.setattr(windows, "_refresh_path", lambda **_: None)
    captured: list[bool] = []

    def fake_install_gnupg(pinned: object, *, run: object, force_admin: bool) -> Path:
        """Record the handed flag and land the binary the verifier probes."""
        del pinned, run
        captured.append(force_admin)
        (binaries / "gpg").write_bytes(b"")
        return binaries / "gpg"

    monkeypatch.setattr(windows, "install_gnupg", fake_install_gnupg)
    chosen = options.Options(
        with_check_deps=False, force_admin=True, apply_arguments=None
    )
    assert windows.run(tmp_path, chosen, _pinned(tmp_path)) == 0
    assert captured == [True]


def test_winget_keeps_its_silent_noninteractive_flags(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """WinGet accepts the same silent, noninteractive flags as before."""
    calls: list[tuple[str, ...]] = []
    monkeypatch.setattr(
        windows.stream,
        "run",
        lambda argv, **options: calls.append(argv) or _completed(),
    )
    windows.install_winget_tool("Oven-sh.Bun", "1.4.4", run=_child())
    assert calls == [
        (
            "winget",
            "install",
            "--accept-package-agreements",
            "--accept-source-agreements",
            "--disable-interactivity",
            "--exact",
            "--id",
            "Oven-sh.Bun",
            "--silent",
            "--source",
            "winget",
            "--version",
            "1.4.4",
        )
    ]
