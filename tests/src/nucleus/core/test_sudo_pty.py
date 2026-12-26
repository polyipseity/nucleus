"""PTY integration for the interactive sudo prompt and its failure detail."""

import os
import select
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import cast

import pytest

"""The POSIX PTY module, or a skip on platforms without it."""
pty = pytest.importorskip("pty")

"""Public API of this test module (empty)."""
__all__ = ()

"""The POSIX PTY is the terminal the fake sudo needs to prompt once."""
_pty_required = pytest.mark.skipif(
    sys.platform == "win32",
    reason="stdlib pty and POSIX terminal semantics are unavailable on Windows",
)

"""The fake sudo records every invocation and checks the typed password."""
_FAKE_SUDO = """#!/bin/sh
printf '%s\\n' "$*" >> "$SUDO_LOG"
printf '[sudo] password: ' >&2
IFS= read -r password
printf 'password=%s\\n' "$password" >> "$SUDO_LOG"
if [ "$SUDO_FAIL" = "1" ]; then
    printf 'a password is required\\n' >&2
    exit 1
fi
exit 0
"""


def _write_stub(tmp_path: Path) -> Path:
    """Create a fake sudo executable on PATH and return its invocation log."""
    stub = tmp_path / "sudo"
    stub.write_text(_FAKE_SUDO, encoding="utf-8")
    stub.chmod(0o755)
    return tmp_path / "sudo.log"


def _run_child(
    tmp_path: Path, log: Path, result: Path, *, fail: bool
) -> tuple[int, str]:
    """Run one SudoSession through a real PTY and return status and terminal text."""
    script = (
        "from pathlib import Path\n"
        "from nucleus.core import sudo\n"
        "session = sudo.SudoSession(interactive=True, interval=3600)\n"
        "try:\n"
        "    session.start()\n"
        "    outcome = 'OK'\n"
        "except sudo.SudoAuthError as error:\n"
        "    outcome = str(error)\n"
        "finally:\n"
        "    session.stop()\n"
        f"Path({str(result)!r}).write_text(outcome, encoding='utf-8')\n"
    )
    # WHY the cast: ty's pty stub may omit openpty on non-POSIX platforms.
    openpty = cast(
        "Callable[[], tuple[int, int]]",
        getattr(pty, "openpty"),  # noqa: B009 -- ty's Windows stub omits openpty
    )
    master, slave = openpty()
    env = dict(os.environ)
    env["PATH"] = f"{tmp_path}:{env.get('PATH', '')}"
    env["SUDO_LOG"] = str(log)
    env["SUDO_FAIL"] = "1" if fail else "0"
    repo = Path(__file__).resolve().parents[4]
    env["PYTHONPATH"] = str(repo / "src")
    child = subprocess.Popen(
        [sys.executable, "-c", script],
        stdin=slave,
        stdout=slave,
        stderr=slave,
        cwd=tmp_path,
        env=env,
        close_fds=True,
    )
    os.close(slave)
    output = bytearray()
    sent = False
    deadline = time.monotonic() + 10
    try:
        while time.monotonic() < deadline:
            ready, _, _ = select.select([master], [], [], 0.05)
            if ready:
                try:
                    chunk = os.read(master, 4096)
                except OSError:
                    break
                if not chunk:
                    break
                output.extend(chunk)
                if not sent and b"[sudo] password:" in output:
                    os.write(master, b"secret\n")
                    sent = True
            if child.poll() is not None and result.exists():
                break
        child.wait(timeout=2)
    finally:
        if child.poll() is None:
            child.kill()
            child.wait(timeout=2)
        os.close(master)
    code = child.returncode
    assert isinstance(code, int)
    return code, output.decode("utf-8", errors="replace")


@_pty_required
def test_interactive_start_prompts_once_over_a_real_pty(tmp_path: Path) -> None:
    """One interactive prompt reads the password and starts one session."""
    log = _write_stub(tmp_path)
    result = tmp_path / "result.txt"
    code, terminal = _run_child(tmp_path, log, result, fail=False)
    assert code == 0
    assert result.read_text(encoding="utf-8") == "OK"
    assert terminal.count("[sudo] password:") == 1
    assert log.read_text(encoding="utf-8").splitlines() == ["-v", "password=secret"]


@_pty_required
def test_interactive_start_failure_reports_command_and_status(tmp_path: Path) -> None:
    """Exit 1 from interactive sudo -v names the command and exact status."""
    log = _write_stub(tmp_path)
    result = tmp_path / "result.txt"
    code, terminal = _run_child(tmp_path, log, result, fail=True)
    assert code == 0
    assert terminal.count("[sudo] password:") == 1
    assert result.read_text(encoding="utf-8") == "sudo -v failed with status 1"
    assert log.read_text(encoding="utf-8").splitlines() == ["-v", "password=secret"]
