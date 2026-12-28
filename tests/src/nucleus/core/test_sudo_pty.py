"""PTY integration for the interactive sudo prompt and its failure detail."""

import os
import re
import select
import subprocess
import sys
import time
from pathlib import Path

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
if [ "$1" = "-n" ] && [ "$2" = "-v" ]; then
    printf 'sudo: a password is required\\n' >&2
    exit 1
fi
if [ "$1" = "-v" ]; then
    printf '[sudo] password: ' > /dev/tty
    IFS= read -r password < /dev/tty
    printf 'password=%s\\n' "$password" >> "$SUDO_LOG"
    if [ "$SUDO_FAIL" = "1" ]; then
        printf 'a password is required\\n' >&2
        exit 1
    fi
    exit 0
fi
exit "${SUDO_CHILD_STATUS:-0}"
"""


def _write_stub(tmp_path: Path) -> Path:
    """Create a fake sudo executable on PATH and return its invocation log."""
    stub = tmp_path / "sudo"
    stub.write_text(_FAKE_SUDO, encoding="utf-8")
    stub.chmod(0o755)
    return tmp_path / "sudo.log"


def _run_pty_script(
    tmp_path: Path,
    log: Path,
    result: Path,
    script: str,
    extra_env: dict[str, str],
) -> tuple[int, str]:
    """Run one child script through a real PTY and return status and terminal text."""
    env = dict(os.environ)
    env.pop("NUCLEUS_NONINTERACTIVE", None)
    env["PATH"] = f"{tmp_path}:{env.get('PATH', '')}"
    env["SUDO_LOG"] = str(log)
    env.update(extra_env)
    repo = Path(__file__).resolve().parents[4]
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


def _run_child(
    tmp_path: Path, log: Path, result: Path, *, fail: bool
) -> tuple[int, str]:
    """Run one SudoSession through a real PTY and return status and terminal text."""
    script = (
        "from pathlib import Path\n"
        "from nucleus.core import sudo\n"
        "session = sudo.SudoSession(interval=3600)\n"
        "try:\n"
        "    session.start()\n"
        "    outcome = 'OK'\n"
        "except sudo.SudoAuthError as error:\n"
        "    outcome = str(error)\n"
        "finally:\n"
        "    session.stop()\n"
        f"Path({str(result)!r}).write_text(outcome, encoding='utf-8')\n"
    )
    return _run_pty_script(
        tmp_path,
        log,
        result,
        script,
        {"SUDO_FAIL": "1" if fail else "0"},
    )


def _run_strict_child(tmp_path: Path, log: Path, result: Path) -> tuple[int, str]:
    """Run one SudoSession under strict mode through a real PTY."""
    script = (
        "from pathlib import Path\n"
        "from nucleus.core import sudo\n"
        "session = sudo.SudoSession(interval=3600)\n"
        "try:\n"
        "    session.start()\n"
        "    outcome = 'OK'\n"
        "except sudo.SudoAuthError as error:\n"
        "    outcome = str(error)\n"
        "finally:\n"
        "    session.stop()\n"
        f"Path({str(result)!r}).write_text(outcome, encoding='utf-8')\n"
    )
    return _run_pty_script(
        tmp_path,
        log,
        result,
        script,
        {"NUCLEUS_NONINTERACTIVE": "1"},
    )


@_pty_required
def test_interactive_start_prompts_once_over_a_real_pty(tmp_path: Path) -> None:
    """One interactive prompt reads the password and starts one session."""
    log = _write_stub(tmp_path)
    result = tmp_path / "result.txt"
    code, terminal = _run_child(tmp_path, log, result, fail=False)
    assert code == 0, terminal
    assert result.read_text(encoding="utf-8") == "OK"
    assert terminal.count("[sudo] password:") == 1
    assert log.read_text(encoding="utf-8").splitlines() == ["-v", "password=secret"]


@_pty_required
def test_interactive_start_uses_controlling_terminal_with_piped_stdio(
    tmp_path: Path,
) -> None:
    """Piped stdio still prompts through the controlling terminal."""
    log = _write_stub(tmp_path)
    result = tmp_path / "result.txt"
    script = (
        "import os\n"
        "from pathlib import Path\n"
        "from nucleus.core import sudo\n"
        "read_end, write_end = os.pipe()\n"
        "os.dup2(read_end, 0)\n"
        "os.close(read_end)\n"
        "os.close(write_end)\n"
        "_stderr_read, write_end = os.pipe()\n"
        "os.dup2(write_end, 2)\n"
        "os.close(write_end)\n"
        "session = sudo.SudoSession(interval=3600)\n"
        "try:\n"
        "    session.start()\n"
        "    outcome = 'OK'\n"
        "except sudo.SudoAuthError as error:\n"
        "    outcome = str(error)\n"
        "finally:\n"
        "    session.stop()\n"
        f"Path({str(result)!r}).write_text(outcome, encoding='utf-8')\n"
    )
    code, terminal = _run_pty_script(tmp_path, log, result, script, {})
    assert code == 0, terminal
    assert result.read_text(encoding="utf-8") == "OK"
    assert terminal.count("[sudo] password:") == 1
    assert log.read_text(encoding="utf-8").splitlines() == ["-v", "password=secret"]


@_pty_required
def test_noninteractive_start_fails_hidden_without_prompt_over_a_pty(
    tmp_path: Path,
) -> None:
    """Strict mode checks the ticket hidden and shows no password prompt."""
    log = _write_stub(tmp_path)
    result = tmp_path / "result.txt"
    code, terminal = _run_strict_child(tmp_path, log, result)
    assert code == 0, terminal
    assert "[sudo] password:" not in terminal
    outcome = result.read_text(encoding="utf-8")
    assert "sudo -n -v failed with status 1" in outcome
    assert "cached sudo ticket" in outcome
    assert outcome.endswith("sudo: a password is required")
    assert log.read_text(encoding="utf-8").splitlines() == ["-n -v"]


@_pty_required
def test_controlling_terminal_probe_reads_tty_with_piped_stdio(
    tmp_path: Path,
) -> None:
    """A controlling PTY answers true even when stdin, stdout, and stderr are pipes."""
    log = _write_stub(tmp_path)
    result = tmp_path / "result.txt"
    script = (
        "import os\n"
        "from pathlib import Path\n"
        "from nucleus.core import sudo\n"
        "read_end, write_end = os.pipe()\n"
        "os.dup2(read_end, 0)\n"
        "os.close(read_end)\n"
        "os.close(write_end)\n"
        "_stderr_read, write_end = os.pipe()\n"
        "os.dup2(write_end, 2)\n"
        "os.close(write_end)\n"
        f"answer = '1' if sudo.controlling_terminal_available() else '0'\n"
        f"Path({str(result)!r}).write_text(answer, encoding='utf-8')\n"
    )
    code, terminal = _run_pty_script(tmp_path, log, result, script, {})
    assert code == 0, terminal
    assert result.read_text(encoding="utf-8") == "1"


@_pty_required
def test_controlling_terminal_probe_is_false_without_a_terminal(tmp_path: Path) -> None:
    """A new session without a controlling terminal answers false."""
    env = dict(os.environ)
    env.pop("NUCLEUS_NONINTERACTIVE", None)
    repo = Path(__file__).resolve().parents[4]
    env["PYTHONPATH"] = str(repo / "src")
    script = (
        "from nucleus.core import sudo\n"
        "print('1' if sudo.controlling_terminal_available() else '0')\n"
    )
    completed = subprocess.run(
        [sys.executable, "-c", script],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        start_new_session=True,
        cwd=tmp_path,
        env=env,
        text=True,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    assert completed.stdout.strip() == "0"


@_pty_required
def test_interactive_start_failure_reports_command_and_status(tmp_path: Path) -> None:
    """Exit 1 from interactive sudo -v names the command and exact status."""
    log = _write_stub(tmp_path)
    result = tmp_path / "result.txt"
    code, terminal = _run_child(tmp_path, log, result, fail=True)
    assert code == 0, terminal
    assert terminal.count("[sudo] password:") == 1
    assert result.read_text(encoding="utf-8") == "sudo -v failed with status 1"
    assert log.read_text(encoding="utf-8").splitlines() == ["-v", "password=secret"]


@_pty_required
def test_reset_health_system_prompts_once_and_reports_child_exit_detail(
    tmp_path: Path,
) -> None:
    """reset-health --system prompts once and names the elevated child's status."""
    log = _write_stub(tmp_path)
    result = tmp_path / "result.txt"
    repo = Path(__file__).resolve().parents[4]
    sudo = tmp_path / "sudo"
    script = (
        "import sys\n"
        "from pathlib import Path\n"
        "from nucleus import Invocation\n"
        "from nucleus_svc import cli, context\n"
        f"context.user_root = lambda: Path({str(tmp_path / 'user')!r})\n"
        f"context.system_root = lambda: Path({str(tmp_path / 'system')!r})\n"
        "context.elevated = lambda: False\n"
        f"context.repository_root = lambda: Path({str(repo)!r})\n"
        "context.host_name = lambda: 'MacBook'\n"
        "cli.sudo.is_interactive = lambda: True\n"
        f"cli.shutil.which = lambda name: {str(sudo)!r} if name == 'sudo' else None\n"
        "status = cli.main(Invocation('svc', ('reset-health', '--system'), "
        "frozenset(), {}))\n"
        f"Path({str(result)!r}).write_text(str(status), encoding='utf-8')\n"
    )
    code, terminal = _run_pty_script(
        tmp_path, log, result, script, {"SUDO_CHILD_STATUS": "7"}
    )
    assert code == 0, terminal
    assert result.read_text(encoding="utf-8") == "7"
    assert terminal.count("[sudo] password:") == 1
    clean = re.sub(r"\x1b\[[0-9;]*m", "", terminal)
    assert "svc: error: nucleus svc reset-health --system failed with status 7" in clean
    log_text = log.read_text(encoding="utf-8")
    lines = log_text.splitlines()
    assert lines[:2] == ["-v", "password=secret"]
    assert lines[2].startswith("-n env ")
    assert "reset-health --system" in log_text


def _write_apply_launcher_stubs(tmp_path: Path) -> tuple[Path, Path]:
    """Create fake uv and the nested apply child, returning logs and script paths."""
    uv = tmp_path / "uv"
    uv.write_text(
        "#!/bin/sh\n"
        'printf \'%s\\n\' "$*" >> "$UV_LOG"\n'
        'exec "$APPLY_PYTHON" "$APPLY_CHILD_SCRIPT"\n',
        encoding="utf-8",
    )
    uv.chmod(0o755)
    child = tmp_path / "apply_child.py"
    child.write_text(
        "import os\n"
        "from pathlib import Path\n"
        "from nucleus_apply import cli\n"
        "outcome = 'OK'\n"
        "try:\n"
        "    session = cli._sudo_session(report=None, stage='health')\n"
        "    session.stop()\n"
        "except cli.ApplyError as error:\n"
        "    outcome = f'ERROR:{error.code}:{error}'\n"
        "marker = os.environ.get('NUCLEUS_NONINTERACTIVE', '')\n"
        "Path(os.environ['APPLY_RESULT']).write_text(\n"
        "    f'{outcome}|marker={marker}', encoding='utf-8'\n"
        ")\n",
        encoding="utf-8",
    )
    return tmp_path / "uv.log", child


def _launcher_script(args: tuple[str, ...]) -> str:
    """Run scripts/apply.py with piped stdin/stderr over a real PTY."""
    apply_path = Path(__file__).resolve().parents[4] / "scripts" / "apply.py"
    return (
        "import os\n"
        "import runpy\n"
        "import sys\n"
        "_read, _write = os.pipe()\n"
        "os.dup2(_read, 0)\n"
        "os.close(_read)\n"
        "os.close(_write)\n"
        "_stderr_read, _write = os.pipe()\n"
        "os.dup2(_write, 2)\n"
        "os.close(_write)\n"
        f"sys.argv = [{str(apply_path)!r}, {', '.join(repr(arg) for arg in args)}]\n"
        f"runpy.run_path({str(apply_path)!r}, run_name='__main__')\n"
    )


@_pty_required
def test_scripts_apply_interactive_prompts_through_the_controlling_terminal(
    tmp_path: Path,
) -> None:
    """Piped apply stdio still prompts through /dev/tty and passes no strict marker."""
    log = _write_stub(tmp_path)
    uv_log, child = _write_apply_launcher_stubs(tmp_path)
    result = tmp_path / "result.txt"
    code, terminal = _run_pty_script(
        tmp_path,
        log,
        result,
        _launcher_script(("status",)),
        {
            "APPLY_PYTHON": sys.executable,
            "APPLY_CHILD_SCRIPT": str(child),
            "APPLY_RESULT": str(result),
            "UV_LOG": str(uv_log),
        },
    )
    assert code == 0, terminal
    assert result.read_text(encoding="utf-8").startswith("OK|marker=")
    assert terminal.count("[sudo] password:") == 1
    assert log.read_text(encoding="utf-8").splitlines() == ["-v", "password=secret"]
    uv_text = uv_log.read_text(encoding="utf-8")
    assert "apply status" in uv_text
    assert "--non-interactive" not in uv_text


@_pty_required
def test_scripts_apply_noninteractive_checks_sudo_hidden_and_propagates_marker(
    tmp_path: Path,
) -> None:
    """The launcher flag reaches the nested apply marker and runs sudo -n -v hidden."""
    log = _write_stub(tmp_path)
    uv_log, child = _write_apply_launcher_stubs(tmp_path)
    result = tmp_path / "result.txt"
    code, terminal = _run_pty_script(
        tmp_path,
        log,
        result,
        _launcher_script(("--non-interactive", "status")),
        {
            "APPLY_PYTHON": sys.executable,
            "APPLY_CHILD_SCRIPT": str(child),
            "APPLY_RESULT": str(result),
            "UV_LOG": str(uv_log),
        },
    )
    assert code == 0, terminal
    outcome = result.read_text(encoding="utf-8")
    assert outcome.startswith("ERROR:1:")
    assert outcome.endswith("|marker=1")
    assert "sudo -n -v failed with status 1" in outcome
    assert "[sudo] password:" not in terminal
    assert log.read_text(encoding="utf-8").splitlines() == ["-n -v"]
    assert "--non-interactive" not in uv_log.read_text(encoding="utf-8")
