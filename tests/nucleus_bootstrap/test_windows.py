"""Tests for the Windows bootstrap flow, with winget and PowerShell stubbed."""

import hashlib
import io
import os
import sys
from pathlib import Path

import pytest

from nucleus.core import process
from nucleus_bootstrap import versions, windows
from nucleus_bootstrap.console import BootstrapError
from nucleus_bootstrap.options import Options

"""Public API of this test module (empty)."""
__all__ = ()

"""The checkout whose ``scripts/bootstrap.env`` pins the real Windows set."""
_REPO_ROOT = Path(__file__).resolve().parents[2]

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

"""A representative dependency env file, mirroring the real sections."""
_VERSION_FILE = """# --- PROVISION: WINDOWS ---------------------------------------------------

NUCLEUS_BUN_VERSION=1.4.4
NUCLEUS_GNUPG_INSTALLER_DATE=20260923
NUCLEUS_GNUPG_INSTALLER_SHA256=ABC
NUCLEUS_GNUPG_VERSION=2.5.24
NUCLEUS_PACKER_VERSION=1.16.0
NUCLEUS_SOPS_VERSION=3.11.0
NUCLEUS_SSH_TO_AGE_VERSION=1.3.0
NUCLEUS_TREEFMT_VERSION=2.6.0
NUCLEUS_UV_VERSION=0.12.17

# --- CHECK-ONLY: WINDOWS --------------------------------------------------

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
    """Write the sample Windows env file and return its parsed pins."""
    text = _VERSION_FILE.replace(
        "NUCLEUS_GNUPG_INSTALLER_SHA256=ABC",
        f"NUCLEUS_GNUPG_INSTALLER_SHA256={installer_sha256}",
    )
    path = tmp_path / "bootstrap.env"
    path.write_text(text, encoding="utf-8")
    return versions.load(path)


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
        "winget:Oven-sh.Bun:1.4.4",
        "gnupg",
        "winget:Hashicorp.Packer:1.16.0",
        "winget:SecretsOPerationS.SOPS:3.11.0",
        "uv",
    ]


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


def test_no_applicable_upgrade_is_success(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Already-current packages are accepted and do not fall back."""
    calls: list[tuple[str, ...]] = []
    monkeypatch.setattr(
        windows.process,
        "run",
        lambda argv, **options: (
            calls.append(argv) or _completed(windows._WINGET_NO_APPLICABLE_UPGRADE)
        ),
    )
    windows.install_winget_tool("Oven-sh.Bun", "1.4.4")
    assert len(calls) == 1
    assert "already installed" in capsys.readouterr().out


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


def test_gnupg_already_installed_is_left_alone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A matching installed GnuPG version skips the download entirely."""
    program_files = tmp_path / "ProgramFiles"
    install_dir = program_files / "GnuPG"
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

    ``scripts/bootstrap.env`` writes this pin in upper case while
    ``hashlib.sha256(...).hexdigest()`` yields lower case by definition, so a
    comparison that reads the spelling refuses the published installer itself.
    """
    payload = b"gnupg installer"
    pin = hashlib.sha256(payload).hexdigest().upper()
    monkeypatch.setenv("ProgramFiles", str(tmp_path / "ProgramFiles"))
    monkeypatch.setattr(windows.shutil, "which", lambda name: f"/bin/{name}")
    calls: list[tuple[str, ...]] = []
    gpg = tmp_path / "ProgramFiles" / "GnuPG" / "gpg.exe"

    def fake_run(argv: tuple[str, ...], **options: object) -> process.Completed:
        """Lay down ``gpg.exe`` from the installer and answer its version."""
        calls.append(argv)
        if argv[0].endswith("gnupg-w32-2.5.24_20260923.exe"):
            gpg.parent.mkdir(parents=True, exist_ok=True)
            gpg.write_bytes(b"")
            return _completed()
        return _completed(stdout="gpg (GnuPG) 2.5.24" if argv[0] == str(gpg) else "")

    def fake_download(url: str, destination: Path) -> None:
        """Write the installer body the pin hashes."""
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(payload)

    monkeypatch.setattr(windows.process, "run", fake_run)
    monkeypatch.setattr(windows, "_download", fake_download)
    windows.install_gnupg(_pinned(tmp_path, pin))
    captured = capsys.readouterr()
    assert calls[0][0].endswith("gnupg-w32-2.5.24_20260923.exe")
    assert calls[0][1:] == ("/S", f"/D={tmp_path / 'ProgramFiles' / 'GnuPG'}")
    assert "GnuPG installer hash mismatch" not in captured.err
    assert "installed successfully" in captured.out


def test_gnupg_installer_timeout_aborts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """An installer still running at its deadline aborts the run, naming both.

    The timeout was previously logged as information and returned, so the run
    carried on and reported the missing Add/Remove entry instead of the hang.
    """
    payload = b"gnupg installer"
    pin = hashlib.sha256(payload).hexdigest()
    monkeypatch.setenv("ProgramFiles", str(tmp_path / "ProgramFiles"))

    def fake_run(argv: tuple[str, ...], **options: object) -> process.Completed:
        """Let the installer outlive its deadline and answer everything else."""
        if argv[0].endswith("gnupg-w32-2.5.24_20260923.exe"):
            raise TimeoutError(f"timed out after {windows._GNUPG_TIMEOUT_SECONDS}s")
        return _completed()

    def fake_download(url: str, destination: Path) -> None:
        """Write the installer body the pin hashes."""
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(payload)

    monkeypatch.setattr(windows.process, "run", fake_run)
    monkeypatch.setattr(windows, "_download", fake_download)
    with pytest.raises(BootstrapError):
        windows.install_gnupg(_pinned(tmp_path, pin))
    message = capsys.readouterr().err
    assert "gnupg-w32-2.5.24_20260923.exe" in message
    assert str(windows._GNUPG_TIMEOUT_SECONDS) in message


def test_gnupg_install_succeeds_only_when_gpg_reports_the_pin(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """An installer that exits zero still fails on a different installed version."""
    payload = b"gnupg installer"
    pin = hashlib.sha256(payload).hexdigest()
    monkeypatch.setenv("ProgramFiles", str(tmp_path / "ProgramFiles"))
    gpg = tmp_path / "ProgramFiles" / "GnuPG" / "gpg.exe"

    def fake_run(argv: tuple[str, ...], **options: object) -> process.Completed:
        """Succeed at both steps while installing the wrong version."""
        if argv[0].endswith("gnupg-w32-2.5.24_20260923.exe"):
            gpg.parent.mkdir(parents=True, exist_ok=True)
            gpg.write_bytes(b"")
            return _completed()
        return _completed(stdout="gpg (GnuPG) 2.5.23" if argv[0] == str(gpg) else "")

    def fake_download(url: str, destination: Path) -> None:
        """Write the installer body the pin hashes."""
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(payload)

    monkeypatch.setattr(windows.process, "run", fake_run)
    monkeypatch.setattr(windows, "_download", fake_download)
    with pytest.raises(BootstrapError):
        windows.install_gnupg(_pinned(tmp_path, pin))
    message = capsys.readouterr().err
    assert str(gpg) in message
    assert "2.5.24" in message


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

    The download is stubbed, so this compares the real ``scripts/bootstrap.env``
    pins against the publisher's record without a network call: a stale build,
    or a digest taken from anywhere but that record, fails here.
    """
    pinned = versions.load(_REPO_ROOT / "scripts" / "bootstrap.env")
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
    """The CHECK-ONLY section splits between WinGet ids and ``uv tool install``."""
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
    assert any(
        line.endswith("WinGet/Links") or line.endswith(r"WinGet\Links")
        for line in lines
    )
    assert any(line.endswith("uv") for line in lines)
    # WHY the host's spelling: the step writes the ``Path`` it was given, which
    # reads with backslashes on Windows and forward slashes on POSIX.
    assert lines[-1] == str(Path("C:/venv/Scripts"))


def test_refresh_path_reads_machine_and_user_values(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """WinGet's registry write is rebuilt into this process's ``PATH``."""
    # WHY: ``_refresh_path`` assigns ``os.environ`` directly, so the original
    # PATH has to be captured for monkeypatch to put back. Without this the
    # whole test process loses its PATH and every later child spawn fails.
    monkeypatch.setenv("PATH", os.environ["PATH"])
    monkeypatch.setattr(
        windows.process,
        "run",
        lambda argv, **options: _completed(stdout="C:/machine;C:/user"),
    )
    monkeypatch.setattr(windows, "_pwsh", lambda: "C:/pwsh.exe")
    monkeypatch.setattr(windows.shutil, "which", lambda name: "C:/pwsh.exe")
    windows._refresh_path()
    assert windows.os.environ["PATH"].endswith("C:/machine;C:/user")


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
