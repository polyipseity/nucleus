"""Tests for the Windows bootstrap flow, with winget and PowerShell stubbed."""

import base64
import hashlib
import io
import os
import shutil
import sys
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import cast

import pytest

from nucleus.core import jsonio, process
from nucleus.core.jsonio import JSON
from nucleus_bootstrap import versions, windows
from nucleus_bootstrap.console import BootstrapError
from nucleus_bootstrap.options import Options
from nucleus_windows.setup_harness_python import (
    HarnessPythonSetupError,
    HarnessPythonVenv,
)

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
NUCLEUS_BUN_VERSION=1.4.4
NUCLEUS_DSC_VERSION=3.3.0
NUCLEUS_GNUPG_INSTALLER_DATE=20260923
NUCLEUS_GNUPG_INSTALLER_SHA256=ABC
NUCLEUS_GNUPG_VERSION=2.5.24
NUCLEUS_PACKER_VERSION=1.16.0
NUCLEUS_SOPS_VERSION=3.11.0
NUCLEUS_SSH_TO_AGE_VERSION=1.3.0
NUCLEUS_TREEFMT_VERSION=2.6.0
NUCLEUS_UV_VERSION=0.12.17
"""

"""A representative shared check-only env file."""
_CHECK_FILE = """# Shared check-only pins.

NUCLEUS_ACTIONLINT_VERSION=1.7.12
NUCLEUS_CHECK_JSONSCHEMA_VERSION=0.38.0
NUCLEUS_YAMLLINT_VERSION=1.37.1
"""


def _completed(
    status: int = 0, stdout: str = "", stderr: str = ""
) -> process.Completed:
    """Return a captured result with the given status and streams."""
    return process.Completed(argv=(), returncode=status, stdout=stdout, stderr=stderr)


def _pinned(tmp_path: Path, installer_sha256: str = "ABC") -> versions.Versions:
    """Write the sample Windows env files and return their parsed pins."""
    text = _PROVISION_FILE.replace(
        "NUCLEUS_GNUPG_INSTALLER_SHA256=ABC",
        f"NUCLEUS_GNUPG_INSTALLER_SHA256={installer_sha256}",
    )
    (tmp_path / "bootstrap.windows.env").write_text(text, encoding="utf-8")
    (tmp_path / "bootstrap.check.env").write_text(_CHECK_FILE, encoding="utf-8")
    return versions.load(tmp_path, "windows")


def test_provision_maps_every_tool(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Each declared Windows tool reaches its own installer, in file order."""
    seen: list[str] = []
    monkeypatch.setattr(
        windows,
        "install_winget_tool",
        lambda identifier, version: seen.append(f"winget:{identifier}:{version}"),
    )
    monkeypatch.setattr(windows, "install_gnupg", lambda pinned: seen.append("gnupg"))
    monkeypatch.setattr(windows, "_install_uv", lambda: seen.append("uv"))
    windows._provision(tmp_path, _pinned(tmp_path))
    assert seen == [
        "winget:7zip.7zip:latest",
        "winget:Oven-sh.Bun:1.4.4",
        "winget:Microsoft.DSC:3.3.0",
        "gnupg",
        "winget:Hashicorp.Packer:1.16.0",
        "winget:SecretsOPerationS.SOPS:3.11.0",
        "uv",
    ]


def test_real_env_pins_the_dsc_engine_at_the_lockfile_version() -> None:
    """Bootstrap provisions the same DSC engine version the apply pins."""
    pinned = versions.load(_REPO_ROOT / "scripts", "windows")
    assert "NUCLEUS_DSC_VERSION" in pinned.keys("provision")
    assert windows.PROVISION_WINGET_IDS["dsc"] == "Microsoft.DSC"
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

    monkeypatch.setattr(windows.process, "run", fake_run)
    windows.install_winget_tool("Oven-sh.Bun", "1.4.4")
    assert calls[0][:3] == ("winget", "install", "--accept-package-agreements")
    assert "--source" in calls[0]
    assert calls[0][-2:] == ("--version", "1.4.4")
    assert len(calls) == 1


def test_latest_omits_the_version_flag(monkeypatch: pytest.MonkeyPatch) -> None:
    """``latest`` installs the newest release with no ``--version``."""
    calls: list[tuple[str, ...]] = []
    monkeypatch.setattr(
        windows.process,
        "run",
        lambda argv, **options: calls.append(argv) or _completed(),
    )
    windows.install_winget_tool("Oven-sh.Bun", "latest")
    assert "--version" not in calls[0]


@pytest.mark.parametrize("status", [2316632107, -1978335189])
def test_no_applicable_upgrade_is_success(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], status: int
) -> None:
    """Already-current packages are accepted and do not fall back.

    WHY both spellings: Windows reports the exit status unsigned (2316632107),
    and the signed spelling names the same 32 bits.
    """
    calls: list[tuple[str, ...]] = []
    monkeypatch.setattr(
        windows.process,
        "run",
        lambda argv, **options: calls.append(argv) or _completed(status),
    )
    windows.install_winget_tool("Oven-sh.Bun", "1.4.4")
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


def test_withdrawn_version_falls_back_to_latest(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A pin that no longer resolves installs the latest release instead."""
    calls: list[tuple[str, ...]] = []

    def fake_run(argv: tuple[str, ...], **options: object) -> process.Completed:
        """Reject a pinned install, then accept the latest."""
        calls.append(argv)
        return _completed(0 if "--version" not in argv else 1)

    monkeypatch.setattr(windows.process, "run", fake_run)
    windows.install_winget_tool("Oven-sh.Bun", "1.0.0")
    assert len(calls) == 2
    assert "--version" not in calls[1]
    assert "Falling back to latest" in capsys.readouterr().out


def _seven_zip_at(tmp_path: Path) -> Path:
    """Create the 7-Zip program the unpacker expects and return it."""
    seven_zip = tmp_path / "ProgramFiles" / "7-Zip" / "7z.exe"
    seven_zip.parent.mkdir(parents=True)
    seven_zip.write_bytes(b"")
    return seven_zip


"""The name ``shutil.which("pwsh")`` returns on Windows, where PATHEXT applies.

WHY pinned here: this host resolves the bare name and the child sees ``pwsh``,
while Windows appends the PATHEXT entry it found and the child sees
``pwsh.EXE``. Pinning the Windows spelling on every host keeps the branch the
runner failed on covered here instead of only on a Windows runner.
"""
_PWSH_ON_WINDOWS = "/PowerShell/pwsh.EXE"


def _pwsh_named(monkeypatch: pytest.MonkeyPatch, name: str) -> None:
    """Make the installer resolve ``pwsh`` under ``name``."""
    monkeypatch.setattr(windows, "_pwsh", lambda: name)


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
        # found, so ``pwsh`` arrives as ``pwsh.EXE`` and a case-sensitive suffix
        # test misses the child that lands the payload.
        program = Path(argv[0]).stem.casefold()
        if program == "7z":
            binary = _extraction_root(argv) / "bin"
            binary.mkdir(parents=True)
            (binary / "gpg.exe").write_bytes(b"gpg")
            (binary / "gpgconf.exe").write_bytes(b"")
            (binary.parent / "$PLUGINSDIR").mkdir()
            return _completed()
        if program == "pwsh":
            # WHY the cast: the stub receives ``process.run``'s keyword arguments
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


def test_gnupg_already_installed_is_left_alone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A matching installed GnuPG version skips the download entirely."""
    program_files = tmp_path / "ProgramFiles"
    install_dir = program_files / "GnuPG" / "bin"
    install_dir.mkdir(parents=True)
    (install_dir / "gpg.exe").write_bytes(b"")
    monkeypatch.setenv("ProgramFiles", str(program_files))
    monkeypatch.setattr(
        windows.process,
        "run",
        lambda argv, **options: _completed(stdout="gpg (GnuPG) 2.5.24"),
    )
    monkeypatch.setattr(
        windows, "_download", lambda url, destination: pytest.fail("downloaded")
    )
    windows.install_gnupg(_pinned(tmp_path))
    assert "already installed" in capsys.readouterr().out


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
    _pwsh_named(monkeypatch, _PWSH_ON_WINDOWS)
    calls: list[tuple[str, ...]] = []
    monkeypatch.setattr(windows.process, "run", _gnupg_children(calls, []))
    monkeypatch.setattr(windows, "_download", _write_installer(payload))
    windows.install_gnupg(_pinned(tmp_path, pin))
    captured = capsys.readouterr()
    assert "GnuPG installer hash mismatch" not in captured.err
    assert "installed successfully" in captured.out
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
    _pwsh_named(monkeypatch, _PWSH_ON_WINDOWS)
    calls: list[tuple[str, ...]] = []
    environments: list[Mapping[str, str]] = []
    monkeypatch.setattr(windows.process, "run", _gnupg_children(calls, environments))
    monkeypatch.setattr(windows, "_download", _write_installer(payload))
    windows.install_gnupg(_pinned(tmp_path, pin))
    install_dir = program_files / "GnuPG"
    assert calls[0][0] == str(seven_zip)
    assert calls[0][1:3] == ("x", "-y")
    assert calls[0][3].startswith("-o")
    assert calls[0][4].endswith("gnupg-w32-2.5.24_20260923.exe")
    assert (install_dir / "bin" / "gpgconf.ctl").read_bytes() == b""
    assert (install_dir / "bin" / "gpg2.exe").read_bytes() == b"gpg"
    assert not (install_dir / "$PLUGINSDIR").exists()
    assert environments[0]["NUCLEUS_GPG_BIN"] == str(install_dir / "bin")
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
    _pwsh_named(monkeypatch, _PWSH_ON_WINDOWS)
    monkeypatch.setattr(
        windows.process,
        "run",
        _gnupg_children([], [], version="gpg (GnuPG) 2.5.23"),
    )
    monkeypatch.setattr(windows, "_download", _write_installer(payload))
    with pytest.raises(BootstrapError):
        windows.install_gnupg(_pinned(tmp_path, pin))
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
        windows.process,
        "run",
        lambda argv, **options: _completed(1),
    )
    monkeypatch.setattr(windows, "_download", _write_installer(payload))
    with pytest.raises(BootstrapError):
        windows.install_gnupg(_pinned(tmp_path, pin))
    message = capsys.readouterr().err
    assert "7-Zip could not unpack gnupg-w32-2.5.24_20260923.exe" in message


def test_gnupg_digest_mismatch_aborts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A downloaded installer whose digest differs never executes."""
    monkeypatch.setenv("ProgramFiles", str(tmp_path / "ProgramFiles"))
    monkeypatch.setattr(
        windows.process,
        "run",
        lambda argv, **options: _completed(stdout=""),
    )

    def fake_download(url: str, destination: Path) -> None:
        """Write an installer body the digest check will reject."""
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(b"other")

    monkeypatch.setattr(windows, "_download", fake_download)
    with pytest.raises(BootstrapError):
        windows.install_gnupg(_pinned(tmp_path))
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
        windows.process, "run", lambda argv, **options: _completed(stdout="")
    )
    requested: list[str] = []

    def fake_urlretrieve(url: str, filename: str | Path) -> None:
        """Record the requested URL and abandon the download."""
        requested.append(url)
        raise OSError("offline")

    monkeypatch.setattr(windows.urllib.request, "urlretrieve", fake_urlretrieve)
    with pytest.raises(BootstrapError):
        windows.install_gnupg(pinned)
    assert len(requested) == 1
    published_name, published_sha256 = _PUBLISHED_GNUPG_INSTALLER
    assert requested[0].rsplit("/", 1)[-1] == published_name
    pinned_sha256 = pinned.required("NUCLEUS_GNUPG_INSTALLER_SHA256").lower()
    assert pinned_sha256 == published_sha256


def test_check_tools_use_winget_and_uv(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The shared check file splits between WinGet ids and ``uv tool install``."""
    seen: list[str] = []
    monkeypatch.setattr(
        windows,
        "install_winget_tool",
        lambda identifier, version: seen.append(f"winget:{identifier}"),
    )
    monkeypatch.setattr(
        windows,
        "_install_uv_tool",
        lambda name, version: seen.append(f"uv:{name}:{version}"),
    )
    windows._provision_check_tools(_pinned(tmp_path))
    assert seen == [
        "winget:rhysd.actionlint",
        "uv:check-jsonschema:0.38.0",
        "uv:yamllint:1.37.1",
    ]


def test_uv_tool_spec_pins_a_version(monkeypatch: pytest.MonkeyPatch) -> None:
    """A version becomes ``name==version``; ``latest`` stays bare."""
    calls: list[tuple[str, ...]] = []
    monkeypatch.setattr(windows.shutil, "which", lambda name: "/bin/uv")
    monkeypatch.setattr(
        windows.process,
        "run",
        lambda argv, **options: calls.append(argv) or _completed(),
    )
    windows._install_uv_tool("yamllint", "1.37.1")
    windows._install_uv_tool("yamllint", "latest")
    assert calls[0][-1] == "yamllint==1.37.1"
    assert calls[1][-1] == "yamllint"


def test_handoff_defaults_the_user_and_sync_flags(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Apply receives the session user plus the selected sync flags, through Python."""
    monkeypatch.setenv("USERNAME", "admin")
    calls: list[tuple[str, ...]] = []
    monkeypatch.setattr(
        windows.process,
        "run",
        lambda argv, **options: calls.append(argv) or _completed(),
    )
    options = Options(
        apply=True, ai_sync=False, replica_sync=True, passthrough=("--vm-setup",)
    )
    windows._hand_off(tmp_path, options)
    argv = calls[0]
    assert argv == (
        sys.executable,
        "-c",
        windows._APPLY_DRIVER,
        str(tmp_path / "src"),
        "--vm-setup",
        "--user",
        "admin",
        "--no-ai-sync",
        "--replica-sync",
    )


def test_handoff_keeps_an_explicit_user(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A user the caller already passed is not duplicated."""
    calls: list[tuple[str, ...]] = []
    monkeypatch.setattr(
        windows.process,
        "run",
        lambda argv, **options: calls.append(argv) or _completed(),
    )
    options = Options(apply=True, passthrough=("--user", "guest"))
    windows._hand_off(tmp_path, options)
    assert calls[0].count("--user") == 1
    assert "--user" in calls[0] and "guest" in calls[0]


def test_handoff_uses_the_target_user_when_given(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``--target-user`` reaches Windows apply as ``--user`` instead of ``USERNAME``."""
    monkeypatch.setenv("USERNAME", "admin")
    calls: list[tuple[str, ...]] = []
    monkeypatch.setattr(
        windows.process,
        "run",
        lambda argv, **options: calls.append(argv) or _completed(),
    )
    options = Options(apply=True, target_user="guest")
    windows._hand_off(tmp_path, options)
    argv = calls[0]
    assert argv == (
        sys.executable,
        "-c",
        windows._APPLY_DRIVER,
        str(tmp_path / "src"),
        "--user",
        "guest",
    )


def test_handoff_keeps_an_explicit_user_over_the_target_user(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A passthrough ``--user`` wins over the bootstrap ``--target-user``."""
    monkeypatch.setenv("USERNAME", "admin")
    calls: list[tuple[str, ...]] = []
    monkeypatch.setattr(
        windows.process,
        "run",
        lambda argv, **options: calls.append(argv) or _completed(),
    )
    options = Options(
        apply=True, target_user="guest", passthrough=("--user", "explicit")
    )
    windows._hand_off(tmp_path, options)
    argv = calls[0]
    assert argv == (
        sys.executable,
        "-c",
        windows._APPLY_DRIVER,
        str(tmp_path / "src"),
        "--user",
        "explicit",
    )


def test_github_path_gets_the_candidate_directories(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Existing tool directories and the harness venv are exported for later steps."""
    local = tmp_path / "LocalAppData"
    (local / "Microsoft" / "WinGet" / "Links").mkdir(parents=True)
    (local / "uv").mkdir()
    monkeypatch.setenv("LOCALAPPDATA", str(local))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    target = tmp_path / "github_path"
    monkeypatch.setenv("GITHUB_PATH", str(target))
    windows._export_github_path(Path("C:/venv/Scripts"))
    lines = target.read_text(encoding="utf-8").splitlines()
    assert any(line.endswith(("WinGet/Links", r"WinGet\Links")) for line in lines)
    assert any(line.endswith("uv") for line in lines)
    # WHY the host's spelling: the step writes the ``Path`` it was given, which
    # reads with backslashes on Windows and forward slashes on POSIX.
    assert lines[-1] == str(Path("C:/venv/Scripts"))


"""The directory ``_refresh_path`` prepends once the registry values are merged."""
_LOCAL_BIN = str(Path.home() / ".local" / "bin")


def _registry_read_returns(monkeypatch: pytest.MonkeyPatch, value: str) -> None:
    """Make ``_refresh_path``'s PowerShell child report the registry ``Path``."""
    monkeypatch.setattr(
        windows.process,
        "run",
        lambda argv, **options: _completed(stdout=value),
    )
    monkeypatch.setattr(windows, "_pwsh", lambda: "C:/pwsh.exe")


def test_refresh_path_keeps_inherited_entries_and_appends_registry(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The process ``PATH`` keeps its order, with absent registry entries last.

    WHY the exact list: GitHub Actions supplies uv from ``C:/hostedtoolcache``,
    which is in the process ``PATH`` and never in the registry, so a refresh that
    replaced the process value with the registry's alone lost it and the harness
    venv step failed. The registry value repeats the inherited Windows entry and
    ends with its separator; the inherited spelling has to keep its place, and
    that trailing separator must not append an empty entry.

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
    windows._refresh_path()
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
    windows._refresh_path()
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
        windows.process,
        "run",
        lambda argv, **options: _completed(status=1, stderr="pwsh failed"),
    )
    monkeypatch.setattr(windows, "_pwsh", lambda: "C:/pwsh.exe")
    with pytest.raises(BootstrapError) as raised:
        windows._refresh_path()
    assert raised.value.reported is True
    assert os.environ["PATH"] == inherited


def test_forward_replaces_output_a_cp1252_console_cannot_carry(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A child's check mark and a decoded byte reach the console instead of aborting.

    WHY this host can prove it: the runner's console code page is cp1252, and the
    captured stream is decoded as UTF-8 with replacement, so U+FFFD arrives here as
    an ordinary character. Both cases failed only on that console, one step after
    the run had done its work.
    """
    payload = "Pester 5.7.1 \u2713\n\ufffd\n"
    buffer = io.BytesIO()
    console = io.TextIOWrapper(buffer, encoding="cp1252", newline="")
    monkeypatch.setattr(windows.sys, "stdout", console)
    windows._forward(_completed(stdout=payload))
    console.flush()
    assert buffer.getvalue() == b"Pester 5.7.1 ?\n?\n"


def test_harness_venv_returns_the_setup_scripts_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The venv comes back from the setup, run against the checkout's lockfile."""
    calls: list[dict[str, object]] = []
    venv = HarnessPythonVenv(
        venv_python="C:/root/envs/harness-python/Scripts/python.exe",
        venv_scripts_dir="C:/root/envs/harness-python/Scripts",
        pyyaml_version="6.0.2",
    )
    monkeypatch.setattr(
        windows, "setup_harness_python", lambda **options: calls.append(options) or venv
    )
    assert windows._harness_python_venv(tmp_path) == Path(venv.venv_scripts_dir)
    assert calls == [
        {"lockfile_path": tmp_path / "src" / "lockfiles" / "lockfile.json"}
    ]


def test_harness_venv_turns_a_failed_setup_into_a_bootstrap_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A setup that reports and raises ends the run instead of returning a path."""

    def fail(**options: object) -> HarnessPythonVenv:
        """Raise the error the setup raises after it reports."""
        raise HarnessPythonSetupError("lockfile not found")

    monkeypatch.setattr(windows, "setup_harness_python", fail)
    with pytest.raises(BootstrapError) as raised:
        windows._harness_python_venv(tmp_path)
    assert raised.value.reported is True
    assert str(raised.value) == "lockfile not found"
