"""Tests for the POSIX bootstrap flow, with every child stubbed."""

import hashlib
import importlib
import inspect
import os
import select
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import override

import pytest

from nucleus.core import cli as core_cli
from nucleus.core import process, stream, sudo
from nucleus.core.cli import Parsed
from nucleus_bootstrap import posix, runner, versions
from nucleus_bootstrap.console import BootstrapError
from nucleus_packages import pwsh_module

"""Public API of this test module (empty)."""
__all__ = ()

"""Put back the variables ``posix.run`` publishes, after every test here.

WHY: the run prepends the Nix profile to ``PATH`` so a ``nix`` it just installed
resolves, and the shared leak check fails whichever test leaves that behind.
"""
pytestmark = pytest.mark.usefixtures("restore_published_environment")

"""A representative POSIX provision env file."""
_PROVISION_FILE = """# POSIX provisioning pins.

NUCLEUS_7ZIP_VERSION=latest
NUCLEUS_GNUPG_INSTALLER_DATE=20260923
NUCLEUS_GNUPG_INSTALLER_SHA256=GPG
NUCLEUS_GNUPG_VERSION=2.5.24
NUCLEUS_NIX_INSTALLER_SHA256=SHA
NUCLEUS_NIX_INSTALLER_URL=https://releases.nixos.org/nix/nix-2.34.6/install
NUCLEUS_SOPS_VERSION=3.11.0
NUCLEUS_SSH_TO_AGE_VERSION=1.3.0
NUCLEUS_UV_VERSION=0.12.17
"""

"""A representative shared check-only env file."""
_CHECK_FILE = """# Shared check-only pins.

NUCLEUS_PWSH_VERSION=7.6.9.0
NUCLEUS_TREEFMT_VERSION=2.6.0
NUCLEUS_YQ_VERSION=4.53.3
"""


def _completed(
    status: int = 0, stdout: str = "", stderr: str = ""
) -> process.Completed:
    """Return a captured result with the given status and streams."""
    return process.Completed(argv=(), returncode=status, stdout=stdout, stderr=stderr)


def _child(verbose: bool = False) -> runner.Runner:
    """Return a bootstrap child runner bound to a hidden or verbose report."""
    return runner.runner(runner.report(verbose))


class _Session(sudo.SudoSession):
    """A session stub that records starts without spawning a prompt."""

    def __init__(self, *, failure: str | None = None) -> None:
        """Hold the optional start failure and the recorded start count."""
        super().__init__(interval=3600)
        self.failure = failure
        self.starts = 0

    @override
    def start(
        self,
        *,
        report: stream.Report | None = None,
        stage: str = "preflight",
    ) -> sudo.SudoSession:
        """Record that a privileged step asked for the session."""
        del report, stage
        self.starts += 1
        if self.failure is not None:
            raise sudo.SudoAuthError(self.failure)
        return self


"""A representative fake sudo script that logs invocations and checks the typed password."""
_FAKE_SUDO = """#!/bin/sh
printf '%s\\n' "$*" >> "$SUDO_LOG"
if [ "$1" = "-n" ] && [ "$2" = "-v" ]; then
    printf 'sudo: a password is required\\n' >&2
    exit 1
fi
if [ "$1" = "-v" ]; then
    printf '[sudo] password: ' > /dev/tty
    IFS= read -r password < /dev/tty
    printf 'password=%s\\n' "$password" >> "$SUDO_LOG"
    exit 0
fi
exit 0
"""


def _run_pty_bootstrap(
    tmp_path: Path, log: Path, result: Path, script: str
) -> tuple[int, str]:
    """Run one bootstrap script through a real PTY and return status and output."""
    pty = importlib.import_module("pty")
    stub = tmp_path / "sudo"
    stub.write_text(_FAKE_SUDO, encoding="utf-8")
    stub.chmod(0o755)
    env = dict(os.environ)
    env.pop(sudo.NONINTERACTIVE_ENV, None)
    env["PATH"] = f"{tmp_path}:{env.get('PATH', '')}"
    env["SUDO_LOG"] = str(log)
    repo = Path(__file__).resolve().parents[3]
    env["PYTHONPATH"] = str(repo / "src")
    master, slave = pty.openpty()  # ty: ignore[possibly-missing-attribute] - POSIX-only pty API
    bootstrap = (
        "import fcntl\n"
        "import os\n"
        "import termios\n"
        "os.setsid()\n"
        "fcntl.ioctl(0, termios.TIOCSCTTY, 0)\n"
        f"{script}"
    )
    process = subprocess.Popen(
        [sys.executable, "-c", bootstrap],
        cwd=tmp_path,
        env=env,
        stdin=slave,
        stdout=slave,
        stderr=slave,
        close_fds=True,
    )
    os.close(slave)
    output = bytearray()
    sent = False
    deadline = time.monotonic() + 10
    status_code: int | None = None
    try:
        while time.monotonic() < deadline:
            ready, _, _ = select.select([master], [], [], 0.05)
            if ready:
                try:
                    chunk = os.read(master, 4096)
                except OSError:
                    chunk = b""
                if chunk:
                    output.extend(chunk)
                    if not sent and b"[sudo] password:" in output:
                        os.write(master, b"secret\n")
                        sent = True
            if status_code is None:
                status_code = process.poll()
            if status_code is not None and result.exists():
                break
        if status_code is None:
            process.kill()
            status_code = process.wait()
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()
        os.close(master)
    return status_code, output.decode("utf-8", errors="replace")


def _pinned(tmp_path: Path, sha: str = "SHA") -> versions.Versions:
    """Write the sample POSIX env files and return their parsed pins."""
    text = _PROVISION_FILE.replace(
        "NUCLEUS_NIX_INSTALLER_SHA256=SHA", f"NUCLEUS_NIX_INSTALLER_SHA256={sha}"
    )
    (tmp_path / "bootstrap.posix.env").write_text(text, encoding="utf-8")
    (tmp_path / "bootstrap.check.env").write_text(_CHECK_FILE, encoding="utf-8")
    return versions.load(tmp_path, "posix")


def test_macos_mount_is_skipped_when_nix_exists(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A host that already carries ``/nix`` takes no action and starts no session."""
    monkeypatch.setattr(posix.sys, "platform", "darwin")
    monkeypatch.setattr(posix, "_nix_mount_present", lambda: True)
    called: list[object] = []
    monkeypatch.setattr(posix.stream, "run", lambda *a, **k: called.append(a))
    session = _Session()
    posix.ensure_macos_nix_mount(run=_child(), session=session)
    assert called == []
    assert session.starts == 0


def test_macos_mount_appends_nix_and_stops(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A missing ``/nix`` verifies a strict ticket and appends through central sudo."""
    monkeypatch.setattr(posix.sys, "platform", "darwin")
    monkeypatch.setattr(posix, "_nix_mount_present", lambda: False)
    monkeypatch.setattr(posix, "_synthetic_conf_declares_nix", lambda: False)
    monkeypatch.setenv(sudo.NONINTERACTIVE_ENV, "1")
    monkeypatch.setenv("NUCLEUS_PRIVILEGE_COMMAND", "/custom/sudo")
    calls: list[tuple[tuple[str, ...], dict[str, object]]] = []

    def fake_run(argv: tuple[str, ...], **options: object) -> process.Completed:
        """Record the verification and the privileged tee invocation."""
        calls.append((argv, options))
        return _completed()

    monkeypatch.setattr(posix.stream, "run", fake_run)
    session = sudo.SudoSession(interval=3600)
    try:
        with pytest.raises(BootstrapError) as raised:
            posix.ensure_macos_nix_mount(run=_child(), session=session)
    finally:
        session.stop()
    captured = capsys.readouterr()
    assert raised.value.code == 1
    assert [call[0] for call in calls] == [
        ("sudo", "-n", "-v"),
        ("sudo", "-n", "tee", "-a", "/etc/synthetic.conf"),
    ]
    assert calls[1][1]["input"] == "nix\n"
    assert "/custom/sudo" not in " ".join(calls[1][0])
    assert "sudo may prompt" not in captured.out + captured.err
    assert "Adding 'nix' to /etc/synthetic.conf." in captured.out
    assert "Reboot once to materialize /nix" in captured.err


def test_macos_mount_strict_without_cached_ticket_fails_before_writing(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Strict mode with no cached ticket fails before the tee and names the ticket."""
    monkeypatch.setattr(posix.sys, "platform", "darwin")
    monkeypatch.setattr(posix, "_nix_mount_present", lambda: False)
    monkeypatch.setattr(posix, "_synthetic_conf_declares_nix", lambda: False)
    monkeypatch.setenv(sudo.NONINTERACTIVE_ENV, "1")
    calls: list[tuple[str, ...]] = []

    def fake_run(argv: tuple[str, ...], **options: object) -> process.Completed:
        """Fail the hidden ticket check and record every invocation."""
        del options
        calls.append(argv)
        return _completed(status=1, stderr="sudo: a password is required")

    monkeypatch.setattr(posix.stream, "run", fake_run)
    session = sudo.SudoSession(interval=3600)
    try:
        with pytest.raises(BootstrapError):
            posix.ensure_macos_nix_mount(run=_child(), session=session)
    finally:
        session.stop()
    err = capsys.readouterr().err
    assert calls == [("sudo", "-n", "-v")]
    assert "noninteractive mode requires a cached sudo ticket" in err
    assert "sudo: a password is required" in err


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="stdlib pty and POSIX terminal semantics are unavailable on Windows",
)
def test_interactive_bootstrap_prompts_once_across_two_privileged_steps(
    tmp_path: Path,
) -> None:
    """One interactive session prompts once and then uses the strict prefix."""
    log = tmp_path / "sudo.log"
    result = tmp_path / "result.txt"
    script = (
        "from pathlib import Path\n"
        "from nucleus.core import sudo\n"
        "from nucleus_bootstrap import posix, runner\n"
        'posix.sys.platform = "darwin"\n'
        "posix._nix_mount_present = lambda: False\n"
        "posix._synthetic_conf_declares_nix = lambda: False\n"
        "session = sudo.SudoSession(interval=3600)\n"
        "run = runner.runner(runner.report(False))\n"
        "outcomes = []\n"
        "try:\n"
        "    for _ in range(2):\n"
        "        try:\n"
        "            posix.ensure_macos_nix_mount(run=run, session=session)\n"
        "        except Exception as error:\n"
        "            outcomes.append(type(error).__name__)\n"
        "finally:\n"
        "    session.stop()\n"
        f"Path({str(result)!r}).write_text(','.join(outcomes), encoding='utf-8')\n"
    )
    status_code, output = _run_pty_bootstrap(tmp_path, log, result, script)
    assert status_code == 0, output
    assert result.read_text(encoding="utf-8") == "BootstrapError,BootstrapError"
    lines = log.read_text(encoding="utf-8").splitlines()
    assert lines == [
        "-v",
        "password=secret",
        "-n tee -a /etc/synthetic.conf",
        "-n tee -a /etc/synthetic.conf",
    ]
    assert output.count("[sudo] password:") == 1


def test_install_downloads_verifies_and_runs_the_installer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The pinned URL is downloaded, its digest checked, and ``sh`` runs it."""
    payload = b"installer"
    sha = hashlib.sha256(payload).hexdigest()
    monkeypatch.setattr(posix.shutil, "which", lambda name: "/nix/bin/nix")
    monkeypatch.setattr(posix, "_activate_nix_profile", lambda: None)
    monkeypatch.setattr(posix, "_require_command", lambda name: None)
    calls: list[tuple[str, ...]] = []

    def fake_run(argv: tuple[str, ...], **options: str) -> process.Completed:
        """Record the call and create the file curl asked for."""
        calls.append(argv)
        if argv[0] == "curl":
            Path(argv[argv.index("-o") + 1]).write_bytes(payload)
        return _completed()

    monkeypatch.setattr(posix.stream, "run", fake_run)
    assert posix.install_nix(
        _pinned(tmp_path, sha), run=_child(), session=_Session()
    ) == Path("/nix/bin/nix")
    assert calls[0] == (
        "curl",
        "-fsSL",
        "https://releases.nixos.org/nix/nix-2.34.6/install",
        "-o",
        calls[0][-1],
    )
    assert calls[1][2] == "--yes"
    assert calls[1][3] == "--no-daemon"


def test_install_accepts_an_upper_case_pin(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A pin written in upper case verifies the same bytes and runs the installer.

    The env file spells digests in upper case while ``hexdigest`` yields lower case,
    so this is the case a spelling-sensitive comparison refuses.
    """
    payload = b"installer"
    sha = hashlib.sha256(payload).hexdigest().upper()
    monkeypatch.setattr(posix.shutil, "which", lambda name: "/nix/bin/nix")
    monkeypatch.setattr(posix, "_activate_nix_profile", lambda: None)
    monkeypatch.setattr(posix, "_require_command", lambda name: None)
    calls: list[tuple[str, ...]] = []

    def fake_run(argv: tuple[str, ...], **options: str) -> process.Completed:
        """Record the call and create the file curl asked for."""
        calls.append(argv)
        if argv[0] == "curl":
            Path(argv[argv.index("-o") + 1]).write_bytes(payload)
        return _completed()

    monkeypatch.setattr(posix.stream, "run", fake_run)
    posix.install_nix(_pinned(tmp_path, sha), run=_child(), session=_Session())
    assert calls[1][1] == calls[0][-1]


def test_install_rejects_a_checksum_mismatch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A digest that does not match the pin aborts before anything executes."""
    monkeypatch.setattr(
        posix.shutil,
        "which",
        lambda name: None if name == "nix" else f"/usr/bin/{name}",
    )

    def fake_run(argv: tuple[str, ...], **options: str) -> process.Completed:
        """Write an installer body the digest check will reject."""
        if argv[0] == "curl":
            Path(argv[argv.index("-o") + 1]).write_bytes(b"other")
        return _completed()

    monkeypatch.setattr(posix.stream, "run", fake_run)
    with pytest.raises(BootstrapError):
        posix.install_nix(
            _pinned(tmp_path, "deadbeef"), run=_child(), session=_Session()
        )
    assert "Nix installer checksum mismatch" in capsys.readouterr().err


def test_install_nix_strict_without_cached_ticket_fails_before_download(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Strict mode with no cached ticket fails before downloading or starting Nix."""
    monkeypatch.setenv(sudo.NONINTERACTIVE_ENV, "1")
    monkeypatch.setattr(posix, "_require_command", lambda name: None)
    calls: list[tuple[str, ...]] = []

    def fake_run(argv: tuple[str, ...], **options: object) -> process.Completed:
        """Fail the hidden ticket check and record every invocation."""
        del options
        calls.append(argv)
        if argv == ("sudo", "-n", "-v"):
            return _completed(status=1, stderr="sudo: a password is required")
        return _completed()

    monkeypatch.setattr(posix.stream, "run", fake_run)
    session = sudo.SudoSession(interval=3600)
    try:
        with pytest.raises(BootstrapError):
            posix.install_nix(_pinned(tmp_path), run=_child(), session=session)
    finally:
        session.stop()
    err = capsys.readouterr().err
    assert calls == [("sudo", "-n", "-v")]
    assert "noninteractive mode requires a cached sudo ticket" in err
    assert "sudo: a password is required" in err


def test_selected_dependencies_lead_with_nix_and_skip_entry_owned_uv(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Nix comes first, uv carries no package, and the check set needs the flag."""
    monkeypatch.setattr(posix.sys, "platform", "linux")
    pinned = _pinned(tmp_path)
    assert [
        dependency.name for dependency in posix.selected_dependencies(pinned, False)
    ] == [
        "nix",
        "7zip",
        "gnupg",
        "sops",
        "ssh-to-age",
    ]
    assert [
        dependency.name for dependency in posix.selected_dependencies(pinned, True)
    ] == ["nix", "7zip", "gnupg", "sops", "ssh-to-age", "pwsh", "treefmt", "yq"]


def test_selected_dependencies_skip_a_tool_scoped_to_another_platform(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A pin scoped to another platform is not converged on this host."""
    text = (
        _PROVISION_FILE
        + "NUCLEUS_LIBNOTIFY_SCOPE=windows\nNUCLEUS_LIBNOTIFY_VERSION=0.8.0\n"
    )
    (tmp_path / "bootstrap.posix.env").write_text(text, encoding="utf-8")
    (tmp_path / "bootstrap.check.env").write_text(_CHECK_FILE, encoding="utf-8")
    monkeypatch.setattr(posix.sys, "platform", "linux")
    names = [
        dependency.name
        for dependency in posix.selected_dependencies(
            versions.load(tmp_path, "posix"), False
        )
    ]
    assert "libnotify" not in names


def test_selected_dependencies_refuse_an_unsupported_platform(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A host that is neither macOS nor Linux is named rather than read as Linux."""
    monkeypatch.setattr(posix.sys, "platform", "freebsd15")
    with pytest.raises(BootstrapError):
        posix.selected_dependencies(_pinned(tmp_path), False)
    assert "freebsd15" in capsys.readouterr().err


def test_run_installs_only_the_missing_dependency_with_status_lines(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A present tool prints one ready line; a missing one installs between lines."""
    monkeypatch.delenv("NO_COLOR", raising=False)
    monkeypatch.delenv("CLICOLOR_FORCE", raising=False)
    monkeypatch.delenv("FORCE_COLOR", raising=False)
    monkeypatch.setattr(posix.sys, "platform", "linux")
    monkeypatch.setattr(posix, "ensure_macos_nix_mount", lambda **_: None)
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for binary in ("nix", "7zz", "gpg", "ssh-to-age"):
        (bin_dir / binary).write_bytes(b"")
    (bin_dir / "sops").write_bytes(b"")
    installed: set[str] = set()

    def fake_which(name: str) -> str | None:
        """Report every tool present except sops until it is installed."""
        if name == "sops":
            return str(bin_dir / "sops") if "sops" in installed else None
        return str(bin_dir / name)

    adds: list[tuple[str, ...]] = []

    def fake_nix(arguments: tuple[str, ...], **options: bool) -> process.Completed:
        """Record the profile add and mark its tool installed."""
        adds.append(arguments)
        installed.add("sops")
        return _completed()

    def fake_run(argv: tuple[str, ...], **options: bool) -> process.Completed:
        """Report a version far above every pin."""
        return _completed(stdout="tool 99.0.0\n")

    monkeypatch.setattr(posix.shutil, "which", fake_which)
    monkeypatch.setattr(posix, "run_nix", fake_nix)
    monkeypatch.setattr(posix.stream, "run", fake_run)
    options = posix.Options(
        with_check_deps=False, force_admin=False, apply_arguments=None
    )
    assert posix.run(tmp_path, options, _pinned(tmp_path), _Session()) == 0
    out = capsys.readouterr().out
    assert adds == [("profile", "add", f"{tmp_path}/src#bootstrap-sops")]
    assert "bootstrap: sops 3.11.0 missing; installing" in out
    assert (
        f"bootstrap: sops 99.0.0 installed at {bin_dir / 'sops'}; "
        "newer than required 3.11.0"
    ) in out
    assert "bootstrap: 7zip 99.0.0 ready at" in out
    assert "newer than required latest" not in out
    assert "Installing bootstrap-managed dependencies" not in out
    assert "already present, skipping installation" not in out


def test_run_collects_every_broken_probe_before_stopping(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Two unreadable versions are both reported, then one summary error."""
    monkeypatch.setattr(posix.sys, "platform", "linux")
    monkeypatch.setattr(posix, "ensure_macos_nix_mount", lambda **_: None)
    monkeypatch.setattr(posix.shutil, "which", lambda name: f"/bin/{name}")
    monkeypatch.setattr(
        posix.stream,
        "run",
        lambda *_args, **_options: _completed(status=3, stderr="boom"),
    )
    adds: list[tuple[str, ...]] = []
    monkeypatch.setattr(
        posix, "run_nix", lambda *a, **k: adds.append(a) or _completed()
    )
    options = posix.Options(
        with_check_deps=False, force_admin=False, apply_arguments=None
    )
    with pytest.raises(BootstrapError):
        posix.run(tmp_path, options, _pinned(tmp_path), _Session())
    err = capsys.readouterr().err
    assert err.count("version command exited with status 3") == 5
    assert "bootstrap stopped after 5 problems" in err
    assert adds == []


def test_run_skips_check_tools_and_modules_without_the_flag(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A default run converges neither the check tools nor the pinned modules."""
    monkeypatch.setattr(posix.sys, "platform", "linux")
    monkeypatch.setattr(posix, "ensure_macos_nix_mount", lambda **_: None)
    monkeypatch.setattr(posix.shutil, "which", lambda name: f"/bin/{name}")
    monkeypatch.setattr(
        posix.stream,
        "run",
        lambda *_args, **_options: _completed(stdout="tool 99.0.0\n"),
    )
    adds: list[tuple[str, ...]] = []
    monkeypatch.setattr(
        posix, "run_nix", lambda *a, **k: adds.append(a) or _completed()
    )
    modules: list[Path] = []
    monkeypatch.setattr(
        posix, "provision_pwsh_modules", lambda root, **_options: modules.append(root)
    )
    options = posix.Options(
        with_check_deps=False, force_admin=False, apply_arguments=None
    )
    session = _Session()
    assert posix.run(tmp_path, options, _pinned(tmp_path), session) == 0
    assert session.starts == 0
    assert modules == []
    assert all("bootstrap-pwsh" not in "#".join(arguments) for arguments in adds)
    assert all("bootstrap-yq" not in "#".join(arguments) for arguments in adds)


def _lockfile(tmp_path: Path, pins: str) -> Path:
    """Write a lockfile carrying ``pins`` as its psgallery section."""
    lockfile = tmp_path / "src" / "lockfiles" / "lockfile.json"
    lockfile.parent.mkdir(parents=True, exist_ok=True)
    lockfile.write_text('{"psgallery": {' + pins + "}}", encoding="utf-8")
    return lockfile


def test_run_installs_the_check_packages_and_converges_the_modules(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``--with-check-deps`` adds one check package per tool, then each module pin."""
    monkeypatch.setattr(posix.sys, "platform", "linux")
    monkeypatch.setattr(posix, "ensure_macos_nix_mount", lambda **_: None)
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    present: set[str] = set()
    for binary in ("nix", "7zz", "gpg", "sops", "ssh-to-age"):
        (bin_dir / binary).write_bytes(b"")
        present.add(binary)

    def fake_which(name: str) -> str | None:
        """Report the provision tools and any check tool already added."""
        return str(bin_dir / name) if name in present else None

    adds: list[tuple[str, ...]] = []

    def fake_nix(arguments: tuple[str, ...], **options: bool) -> process.Completed:
        """Record the profile add and make its tool resolvable."""
        adds.append(arguments)
        tool = arguments[2].rsplit("#bootstrap-", 1)[-1]
        (bin_dir / tool).write_bytes(b"")
        present.add(tool)
        return _completed()

    order: list[str] = []

    def fake_modules(root: Path, **_options: object) -> None:
        """Record that the modules converge after every dependency."""
        order.append(f"modules after {len(adds)} installs")

    monkeypatch.setattr(posix.shutil, "which", fake_which)
    monkeypatch.setattr(posix, "run_nix", fake_nix)
    monkeypatch.setattr(
        posix.stream,
        "run",
        lambda *_args, **_options: _completed(stdout="tool 99.0.0\n"),
    )
    monkeypatch.setattr(posix, "provision_pwsh_modules", fake_modules)
    options = posix.Options(
        with_check_deps=True, force_admin=False, apply_arguments=None
    )
    assert posix.run(tmp_path, options, _pinned(tmp_path), _Session()) == 0
    added = [arguments[2].rsplit("#", 1)[-1] for arguments in adds]
    assert added == [
        "bootstrap-pwsh",
        "bootstrap-treefmt",
        "bootstrap-yq",
    ]
    assert order == ["modules after 3 installs"]


def test_run_hands_apply_to_the_launcher_after_the_dependencies(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """``bootstrap apply`` runs the Python launcher and prints no hint."""
    monkeypatch.setattr(posix.sys, "platform", "linux")
    monkeypatch.setattr(posix, "ensure_macos_nix_mount", lambda **_: None)
    monkeypatch.setattr(posix.shutil, "which", lambda name: f"/bin/{name}")
    monkeypatch.setattr(
        posix.stream,
        "run",
        lambda *_args, **_options: _completed(stdout="tool 99.0.0\n"),
    )
    monkeypatch.setattr(posix, "run_nix", lambda *a, **k: _completed())
    monkeypatch.setattr(
        posix,
        "provision_pwsh_modules",
        lambda root, **_options: pytest.fail("modules without flag"),
    )
    calls: list[tuple[Path, tuple[str, ...]]] = []
    monkeypatch.setattr(
        posix,
        "handoff",
        type(
            "Handoff",
            (),
            {"run": staticmethod(lambda root, args: calls.append((root, args)) or 5)},
        ),
    )
    options = posix.Options(
        with_check_deps=False,
        force_admin=False,
        apply_arguments=("--no-ai-sync",),
    )
    assert posix.run(tmp_path, options, _pinned(tmp_path), _Session()) == 5
    assert calls == [(tmp_path, ("--no-ai-sync",))]
    assert "dependencies ready" not in capsys.readouterr().out


def test_run_never_reaches_apply_when_a_dependency_is_missing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A failed install ends the run before the launcher can configure the host."""
    monkeypatch.setattr(posix.sys, "platform", "linux")
    monkeypatch.setattr(posix, "ensure_macos_nix_mount", lambda **_: None)
    monkeypatch.setattr(
        posix.shutil,
        "which",
        lambda name: None if name == "sops" else f"/bin/{name}",
    )
    monkeypatch.setattr(
        posix.stream,
        "run",
        lambda *_args, **_options: _completed(stdout="tool 99.0.0\n"),
    )
    monkeypatch.setattr(posix, "run_nix", lambda *a, **k: _completed(status=1))
    monkeypatch.setattr(
        posix,
        "handoff",
        type(
            "Handoff",
            (),
            {"run": staticmethod(lambda *a: pytest.fail("applied"))},
        ),
    )
    options = posix.Options(
        with_check_deps=False,
        force_admin=False,
        apply_arguments=(),
    )
    with pytest.raises(BootstrapError):
        posix.run(tmp_path, options, _pinned(tmp_path), _Session())


def test_pwsh_modules_install_only_a_missing_pin(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A missing module installs between its two lines; a present one is ready."""
    monkeypatch.delenv("NO_COLOR", raising=False)
    monkeypatch.delenv("CLICOLOR_FORCE", raising=False)
    monkeypatch.delenv("FORCE_COLOR", raising=False)
    _lockfile(tmp_path, '"Pester": "5.7.1", "PSScriptAnalyzer": "1.25.0"')
    monkeypatch.setattr(
        posix.shutil, "which", lambda name: "/usr/bin/pwsh" if name == "pwsh" else None
    )
    listings: list[str] = []
    installed: list[tuple[str, ...]] = []
    runners: list[pwsh_module.InstallRunner] = []

    def fake_run(argv: tuple[str, ...], **options: bool) -> process.Completed:
        """Answer the module listing, adding Pester once it is installed."""
        module = argv[argv.index("-Command") + 1]
        assert "Get-Module" in module
        listings.append(module)
        rows = "PSScriptAnalyzer|1.25.0|/opt/PSScriptAnalyzer\n"
        if installed:
            rows += "Pester|5.7.1|/opt/Pester\n"
        return _completed(stdout=rows)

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

    monkeypatch.setattr(posix.stream, "run", fake_run)
    monkeypatch.setattr(pwsh_module, "run", fake_install)
    child = _child()
    session = _Session()
    posix.provision_pwsh_modules(tmp_path, run=child, session=session)
    out = capsys.readouterr().out
    analyzer = Path("/opt/PSScriptAnalyzer")
    assert installed == [("/usr/bin/pwsh", "Pester", "5.7.1")]
    assert session.starts == 1
    assert runners == [child]
    assert "bootstrap: Pester 5.7.1 missing; installing" in out
    assert "bootstrap: Pester 5.7.1 installed at" in out
    assert f"bootstrap: PSScriptAnalyzer 1.25.0 ready at {analyzer}" in out


@pytest.mark.parametrize(("verbose", "visible"), ((False, False), (True, True)))
def test_pwsh_module_install_child_follows_bootstrap_verbose(
    verbose: bool,
    visible: bool,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The module install child stays hidden by default and streams when verbose."""
    _lockfile(tmp_path, '"Pester": "5.7.1"')
    pwsh = tmp_path / "pwsh"
    pwsh.write_text("", encoding="utf-8")
    pwsh.chmod(0o755)
    monkeypatch.setattr(
        posix.shutil, "which", lambda name: str(pwsh) if name == "pwsh" else None
    )
    real_run = stream.run
    script = "print('module-install-marker', flush=True)\n"
    installs: list[dict[str, object]] = []

    def fake_run(command, **options):
        """Answer module listings and route the installer through a Python child."""
        program = command[command.index("-Command") + 1]
        if program == posix.status.MODULE_LISTING_COMMAND:
            rows = f"Pester|5.7.1|{tmp_path / 'Pester'}\n" if installs else ""
            return _completed(stdout=rows)
        installs.append(options)
        return real_run((sys.executable, "-c", script), **options)

    monkeypatch.setattr(posix.stream, "run", fake_run)
    posix.provision_pwsh_modules(tmp_path, run=_child(verbose), session=_Session())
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
    _lockfile(tmp_path, '"Pester": "5.7.1"')
    monkeypatch.setattr(
        posix.shutil, "which", lambda name: "/usr/bin/pwsh" if name == "pwsh" else None
    )
    calls: list[tuple[str, ...]] = []

    def fake_run(argv: tuple[str, ...], **options: bool) -> process.Completed:
        """Fail the listing and record that no helper was invoked."""
        calls.append(argv)
        return _completed(status=2, stderr="boom")

    monkeypatch.setattr(posix.stream, "run", fake_run)
    with pytest.raises(BootstrapError) as raised:
        posix.provision_pwsh_modules(tmp_path, run=_child(), session=_Session())
    assert raised.value.code == 1
    assert "failed to list the PowerShell modules" in capsys.readouterr().err
    assert len(calls) == 1


def test_pwsh_module_provisioning_missing_ticket_fails_before_the_install(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A strict run without a cached ticket fails before the module install child."""
    _lockfile(tmp_path, '"Pester": "5.7.1"')
    monkeypatch.setattr(
        posix.shutil, "which", lambda name: "/usr/bin/pwsh" if name == "pwsh" else None
    )
    monkeypatch.setenv(sudo.NONINTERACTIVE_ENV, "1")
    calls: list[tuple[str, ...]] = []

    def fake_run(argv: tuple[str, ...], **options: object) -> process.Completed:
        """Answer the listing and fail the hidden ticket check."""
        del options
        calls.append(argv)
        if argv == ("sudo", "-n", "-v"):
            return _completed(status=1, stderr="sudo: a password is required")
        return _completed()

    monkeypatch.setattr(posix.stream, "run", fake_run)
    monkeypatch.setattr(
        pwsh_module,
        "run",
        lambda parsed, *, run: pytest.fail("module command ran without a ticket"),
    )
    session = sudo.SudoSession(interval=3600)
    try:
        with pytest.raises(BootstrapError):
            posix.provision_pwsh_modules(tmp_path, run=_child(), session=session)
    finally:
        session.stop()
    err = capsys.readouterr().err
    assert "noninteractive mode requires a cached sudo ticket" in err
    assert "sudo: a password is required" in err
    assert ("sudo", "-n", "-v") in calls


def test_pwsh_module_provisioning_without_pins_never_starts_a_session(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A lockfile with nothing pinned never starts a session or prompts."""
    _lockfile(tmp_path, "")
    monkeypatch.setattr(
        posix.shutil, "which", lambda name: "/usr/bin/pwsh" if name == "pwsh" else None
    )
    calls: list[tuple[str, ...]] = []

    def fake_run(argv: tuple[str, ...], **options: bool) -> process.Completed:
        """Answer the listing with no installed modules."""
        calls.append(argv)
        return _completed()

    monkeypatch.setattr(posix.stream, "run", fake_run)
    session = _Session()
    posix.provision_pwsh_modules(tmp_path, run=_child(), session=session)
    assert len(calls) == 1
    assert session.starts == 0


def test_pwsh_module_provisioning_without_pwsh_is_a_hard_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """No ``pwsh`` means the pinned modules cannot converge, which is an error."""
    monkeypatch.setattr(posix.shutil, "which", lambda name: None)
    with pytest.raises(BootstrapError):
        posix.provision_pwsh_modules(tmp_path, run=_child(), session=_Session())
    assert "pwsh is required" in capsys.readouterr().err


def test_posix_bootstrap_streams_install_child(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The installer streams its marker and failure before exit."""
    payload = b"installer"
    sha = hashlib.sha256(payload).hexdigest()
    ready = tmp_path / "ready"
    gate = tmp_path / "gate"
    script = (
        "import pathlib, sys, time\n"
        'print("posix-marker", flush=True)\n'
        f"pathlib.Path({str(ready)!r}).touch()\n"
        f"while not pathlib.Path({str(gate)!r}).exists():\n"
        "    time.sleep(0.02)\n"
        'print("posix-error", file=sys.stderr, flush=True)\n'
        "raise SystemExit(7)\n"
    )
    observed: list[tuple[tuple[str, ...], dict[str, object]]] = []
    real_run = stream.run

    def fake_run(command, **options):
        """Provide curl output and run the installer through a real child."""
        observed.append((tuple(command), dict(options)))
        if command[0] == "curl":
            Path(command[command.index("-o") + 1]).write_bytes(payload)
            return process.Completed(
                argv=tuple(command), returncode=0, stdout="", stderr=""
            )
        forwarded = dict(options)
        forwarded["shown_argv"] = tuple(command)
        return real_run((sys.executable, "-c", script), **forwarded)

    monkeypatch.setattr(posix.shutil, "which", lambda name: "/usr/bin/" + name)
    monkeypatch.setattr(posix.stream, "run", fake_run)
    monkeypatch.setenv("NUCLEUS_TEST_SECRET", "must-not-appear")
    errors: list[Exception] = []

    def install() -> None:
        """Run the installer and record the failure it raises."""
        try:
            posix.install_nix(
                _pinned(tmp_path, sha), run=_child(True), session=_Session()
            )
        except Exception as error:  # noqa: BLE001 -- asserted below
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
            if ready.exists() and "posix-marker" in output:
                break
            time.sleep(0.02)
        assert thread.is_alive()
        assert ready.exists()
        assert "posix-marker" in output
        assert "bootstrap: running sh" in error
        gate.write_text("release", encoding="utf-8")
    finally:
        if thread.is_alive():
            gate.write_text("release", encoding="utf-8")
        thread.join(timeout=5)
    captured = capsys.readouterr()
    output += captured.out
    error += captured.err
    assert not thread.is_alive()
    assert len(errors) == 1
    assert isinstance(errors[0], BootstrapError)
    assert errors[0].code == 7
    assert "bootstrap: posix-marker" in output
    assert "bootstrap: posix-error" in error
    assert all(options["display"] is stream.Display.LIVE for _, options in observed)
    assert all(options["label"] == "bootstrap" for _, options in observed)
    assert all(options["stage"] == "deps" for _, options in observed)
    assert all(isinstance(options["report"], stream.Report) for _, options in observed)
    assert "must-not-appear" not in output
    assert "must-not-appear" not in error


def test_profile_add_collision_keeps_nix_output_and_status(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A profile file collision fails verbatim with no extra bootstrap line."""
    monkeypatch.delenv("NO_COLOR", raising=False)
    monkeypatch.delenv("CLICOLOR_FORCE", raising=False)
    monkeypatch.delenv("FORCE_COLOR", raising=False)
    monkeypatch.setattr(posix.sys, "platform", "linux")
    monkeypatch.setattr(posix, "ensure_macos_nix_mount", lambda **_: None)
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for binary in ("nix", "7zz", "gpg", "ssh-to-age"):
        (bin_dir / binary).write_bytes(b"")
    collision = (
        "error: An existing package already provides the following file:\n\n"
        "       /nix/store/old-bootstrap-deps/bin/gpgtar\n"
    )

    def fake_which(name: str) -> str | None:
        """Report every tool present except sops, which needs the profile add."""
        return None if name == "sops" else str(bin_dir / name)

    calls: list[tuple[str, ...]] = []

    def fake_run(argv: tuple[str, ...], **_options: bool) -> process.Completed:
        """Record every call and fail only the profile add with the collision."""
        calls.append(argv)
        if "profile" in argv and "add" in argv:
            return _completed(status=3, stderr=collision)
        return _completed(stdout="tool 99.0.0\n")

    monkeypatch.setattr(posix.shutil, "which", fake_which)
    monkeypatch.setattr(posix.stream, "run", fake_run)
    options = posix.Options(
        with_check_deps=False, force_admin=False, apply_arguments=None
    )
    with pytest.raises(BootstrapError) as raised:
        posix.run(tmp_path, options, _pinned(tmp_path), _Session())
    assert raised.value.code == 3
    captured = capsys.readouterr()
    assert captured.err == ""
    assert "bootstrap: error" not in captured.err
    assert "bootstrap: sops 3.11.0 missing; installing" in captured.out
    nix_calls = [call for call in calls if call[0] == "nix"]
    assert len(nix_calls) == 1
    assert nix_calls[0][0] == "nix"
    assert "profile" in nix_calls[0]
    assert "add" in nix_calls[0]
    assert f"{tmp_path}/src#bootstrap-sops" in nix_calls[0]
    assert all("remove" not in call for call in calls)


@pytest.mark.parametrize(("verbose", "visible"), ((False, False), (True, True)))
def test_run_probe_output_follows_verbose(
    verbose: bool,
    visible: bool,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Hidden probes keep status lines while verbose streams announcements and output."""
    monkeypatch.setattr(posix.sys, "platform", "linux")
    monkeypatch.setattr(posix, "ensure_macos_nix_mount", lambda **_: None)
    sops = tmp_path / "sops"
    monkeypatch.setattr(posix.shutil, "which", lambda name: str(tmp_path / name))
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

    monkeypatch.setattr(posix.stream, "run", fake_run)
    options = posix.Options(
        with_check_deps=False,
        force_admin=False,
        apply_arguments=None,
        verbose=verbose,
    )
    assert posix.run(tmp_path, options, _pinned(tmp_path), _Session()) == 0
    captured = capsys.readouterr()
    combined = captured.out + captured.err
    assert f"bootstrap: sops 99.0.0 ready at {sops}" in captured.out
    if visible:
        assert "bootstrap: running" in captured.err
        assert "bootstrap: probe-marker" in combined
        assert "bootstrap: probe-stderr" in combined
    else:
        assert "bootstrap: running" not in captured.err
        assert "probe-marker" not in combined
        assert "probe-stderr" not in combined


def _route_installer(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    payload: bytes,
    script: str,
) -> None:
    """Route curl to a payload write and ``sh`` to a Python installer child."""
    real_run = stream.run

    def fake_run(command, **options):
        """Write the curl target or run the installer script as a Python child."""
        if command[0] == "curl":
            Path(command[command.index("-o") + 1]).write_bytes(payload)
            return _completed()
        forwarded = dict(options)
        forwarded["shown_argv"] = tuple(command)
        return real_run((sys.executable, "-c", script), **forwarded)

    monkeypatch.setattr(posix.shutil, "which", lambda name: "/usr/bin/" + name)
    monkeypatch.setattr(posix, "_activate_nix_profile", lambda: None)
    monkeypatch.setattr(posix, "_require_command", lambda name: None)
    monkeypatch.setattr(posix.stream, "run", fake_run)


def test_install_hidden_success_hides_installer_output(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A hidden installer success emits no child chatter."""
    payload = b"installer"
    sha = hashlib.sha256(payload).hexdigest()
    _route_installer(
        tmp_path,
        monkeypatch,
        payload,
        "print('installer-marker', flush=True)\nprint('installer-err', flush=True)\n",
    )
    assert posix.install_nix(
        _pinned(tmp_path, sha), run=_child(), session=_Session()
    ) == Path("/usr/bin/nix")
    captured = capsys.readouterr()
    assert "installer-marker" not in captured.out + captured.err
    assert "installer-err" not in captured.out + captured.err


def test_install_hidden_failure_prints_bounded_tail_and_hint(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A hidden installer failure prints the last 20 lines and the verbose hint."""
    payload = b"installer"
    sha = hashlib.sha256(payload).hexdigest()
    script = (
        "for index in range(30):\n"
        "    print(f'line-{index}', flush=True)\n"
        "raise SystemExit(7)\n"
    )
    _route_installer(tmp_path, monkeypatch, payload, script)
    with pytest.raises(BootstrapError) as raised:
        posix.install_nix(_pinned(tmp_path, sha), run=_child(), session=_Session())
    assert raised.value.code == 7
    captured = capsys.readouterr()
    err = captured.err
    assert "bootstrap: error: hidden child failed with status 7" in err
    for index in range(10, 30):
        assert f"bootstrap: line-{index}\n" in err
    for index in range(10):
        assert f"line-{index}\n" not in err
    assert err.rstrip().endswith("bootstrap: run again with --verbose for full output")
    assert "log:" not in err
    assert not list(tmp_path.glob("*.log"))


def test_install_hidden_failure_byte_caps_the_tail(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The hidden installer failure tail is capped at 4096 bytes."""
    payload = b"installer"
    sha = hashlib.sha256(payload).hexdigest()
    _route_installer(
        tmp_path,
        monkeypatch,
        payload,
        "print('z' * 5000, flush=True)\nraise SystemExit(7)\n",
    )
    with pytest.raises(BootstrapError):
        posix.install_nix(_pinned(tmp_path, sha), run=_child(), session=_Session())
    err = capsys.readouterr().err
    assert "bootstrap: " + ("z" * 4096) in err
    assert "bootstrap: " + ("z" * 4097) not in err
    assert err.rstrip().endswith("bootstrap: run again with --verbose for full output")


def test_installer_requires_keyword_only_run() -> None:
    """The POSIX installer helper takes ``run`` by keyword only."""
    parameter = inspect.signature(posix._installer).parameters["run"]
    assert parameter.kind is inspect.Parameter.KEYWORD_ONLY
