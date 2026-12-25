"""The bootstrap-only F1 output helper in bash and PowerShell."""

import os
import sys

import pytest

from tests.scripts_support import REPO_ROOT, capture, require_tool

"""Public API of this test module (empty)."""
__all__ = ()

_BASH_HELPER = REPO_ROOT / "src/nucleus_utils/shell/bootstrap-output.sh"
_PS_HELPER = REPO_ROOT / "src/nucleus_utils/shell/bootstrap-output.ps1"
_ESC = "\x1b"


def _bash_env(**extra: str) -> dict[str, str]:
    """Return an environment that runs the helper with clean colour variables."""
    env = dict(os.environ)
    env.pop("NO_COLOR", None)
    env.pop("FORCE_COLOR", None)
    env.pop("CLICOLOR_FORCE", None)
    env.update(extra)
    return env


@pytest.mark.skipif(sys.platform == "win32", reason="bash helper is POSIX-only")
def test_bash_helper_is_plain_without_colour() -> None:
    bash = require_tool("bash")
    completed = capture(
        (bash, "-c", '. "$1"; bootstrap_say "hello"', "bash", str(_BASH_HELPER)),
        env=_bash_env(),
    )
    assert completed.returncode == 0, completed.stderr
    assert completed.stdout == "bootstrap: hello\n"
    assert completed.stderr == ""


@pytest.mark.skipif(sys.platform == "win32", reason="bash helper is POSIX-only")
def test_bash_helper_styles_info_and_error_like_python() -> None:
    bash = require_tool("bash")
    completed = capture(
        (
            bash,
            "-c",
            '. "$1"; bootstrap_say "hello"; bootstrap_error "bad"',
            "bash",
            str(_BASH_HELPER),
        ),
        env=_bash_env(FORCE_COLOR="1"),
    )
    assert completed.returncode == 0
    assert completed.stdout == f"{_ESC}[1mbootstrap{_ESC}[0m: hello\n"
    assert completed.stderr == (
        f"{_ESC}[1mbootstrap{_ESC}[0m: {_ESC}[1m{_ESC}[31merror{_ESC}[0m: bad\n"
    )


@pytest.mark.skipif(sys.platform == "win32", reason="bash helper is POSIX-only")
def test_bash_helper_no_color_beats_force_color() -> None:
    bash = require_tool("bash")
    completed = capture(
        (
            bash,
            "-c",
            '. "$1"; bootstrap_say "hello"',
            "bash",
            str(_BASH_HELPER),
        ),
        env=_bash_env(FORCE_COLOR="1", NO_COLOR="1"),
    )
    assert completed.stdout == "bootstrap: hello\n"


def test_powershell_helper_styles_info_and_error_like_python() -> None:
    pwsh = require_tool("pwsh")
    env = _bash_env(FORCE_COLOR="1")
    env["PSModulePath"] = ""
    completed = capture(
        (
            pwsh,
            "-NoProfile",
            "-Command",
            f'. "{_PS_HELPER}"; Write-BootstrapInfo "hello"; Write-BootstrapError "bad"',
        ),
        env=env,
    )
    assert completed.returncode == 0, completed.stderr
    assert completed.stdout == f"{_ESC}[1mbootstrap{_ESC}[0m: hello\n"
    assert completed.stderr == (
        f"{_ESC}[1mbootstrap{_ESC}[0m: {_ESC}[1m{_ESC}[31merror{_ESC}[0m: bad\n"
    )


def test_powershell_helper_no_color_beats_force_color() -> None:
    pwsh = require_tool("pwsh")
    env = _bash_env(FORCE_COLOR="1", NO_COLOR="1")
    env["PSModulePath"] = ""
    completed = capture(
        (
            pwsh,
            "-NoProfile",
            "-Command",
            f'. "{_PS_HELPER}"; Write-BootstrapInfo "hello"',
        ),
        env=env,
    )
    assert completed.stdout == "bootstrap: hello\n"
