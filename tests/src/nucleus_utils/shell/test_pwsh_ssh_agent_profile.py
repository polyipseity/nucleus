"""The POSIX PowerShell profile exports the SSH agent environment.

The profile is a Nix-substituted template, so its behaviour exists only after
substitution: this suite performs the same replacement ``src/nucleus_utils/pwsh.nix``
does and loads the result in pwsh, which is the only way to observe the exported
variables.
"""

import re
import sys
from pathlib import Path

import pytest

from tests.scripts_support import REPO_ROOT, capture, environment, require_tool

"""Public API of this test module (empty)."""
__all__ = ()

"""The shared PowerShell profile template."""
_PROFILE_TEMPLATE = REPO_ROOT / "src/nucleus_utils/shell/profile.ps1.in"

"""The fake SSH socket path the POSIX profile test exports."""
_FAKE_SOCKET = "/tmp/nucleus-test-gpg-agent.ssh"

"""The PowerShell expression that reads the exported socket."""
_PS_SOCKET_EXPR = "$env:SSH_AUTH_SOCK"

"""The PowerShell expression that reports whether SSH_AUTH_SOCK is absent."""
_PS_SOCKET_STATE = (
    'if ($null -eq $env:SSH_AUTH_SOCK) { "absent" } else { $env:SSH_AUTH_SOCK }'
)

"""The PowerShell expression that reports whether GPG_TTY is absent."""
_PS_TTY_STATE = 'if ($null -eq $env:GPG_TTY) { "absent" } else { $env:GPG_TTY }'

"""The substitution pairs matching the product token lists."""
_SUBSTITUTIONS: tuple[tuple[str, str], ...] = (
    ("__MANAGED_PREPEND_PATH__", "# substituted for test"),
    ("__MANAGED_APPEND_PATH__", "# substituted for test"),
    ('"__ENV_CC__"', '"cc"'),
    ('"__ENV_CXX__"', '"c++"'),
    ('"__ENV_LD__"', '"ld"'),
    ('"__ENV_SSH_AUTH_SOCK__"', ""),
    ('"__DEFAULT_DEV_TOOLS_PATH__"', '"/tmp"'),
    ('"__SSH_AGENT_TTY_BIN__"', '"/usr/bin/tty"'),
    ('"__GPG_CONNECT_AGENT_BIN__"', '"/usr/bin/true"'),
    ('"__AGENT_ENV_VAR_NAMES__"', '"NUCLEUS_TEST_AGENT"'),
    ('"__AGENT_DEVIN_POSIX_PATH__"', '"/tmp/nucleus-test-absent-devin"'),
    ("__NUCLEUS_PREPEND_PATH__", "# substituted for test"),
    ("__NUCLEUS_APPEND_PATH__", "# substituted for test"),
    ('"__NUCLEUS_LLVM_BIN_DIR__"', '"/tmp"'),
    ("__NUCLEUS_SHELL_LABEL__", "shell integration"),
)


@pytest.fixture(autouse=True)
def _pwsh_present() -> None:
    """Require pwsh before the suite starts."""
    require_tool("pwsh")


def _make_profile(directory: Path, socket: str) -> Path:
    """Substitute the template tokens and write a temporary ``profile.ps1``."""
    text = _PROFILE_TEMPLATE.read_text(encoding="utf-8")
    for token, replacement in _SUBSTITUTIONS:
        if token == '"__ENV_SSH_AUTH_SOCK__"':
            replacement = f'"{socket}"'
        text = text.replace(token, replacement)
    profile = directory / "profile.ps1"
    profile.write_text(text, encoding="utf-8")
    return profile


def _profile_value(profile: Path, expression: str) -> str:
    """Load ``profile`` in pwsh with no inherited agent environment and read it."""
    pwsh = require_tool("pwsh")
    escaped_path = str(profile).replace("'", "''")
    completed = capture(
        (pwsh, "-NoProfile", "-Command", f". '{escaped_path}'; {expression}"),
        cwd=profile.parent,
        env=environment(SSH_AUTH_SOCK=None, GPG_TTY=None),
        input_text="",
    )
    return (completed.stdout + completed.stderr).strip()


def test_every_template_token_is_substituted(tmp_path: Path) -> None:
    """No placeholder remains after the product's substitution list runs."""
    profile = _make_profile(tmp_path, _FAKE_SOCKET)
    leftover = re.findall(r"__[A-Z_]+__", profile.read_text(encoding="utf-8"))
    assert leftover == [], f"unsubstituted token(s): {' '.join(leftover)}"


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="the POSIX branch of the profile does not run on Windows",
)
def test_profile_exports_ssh_auth_sock(tmp_path: Path) -> None:
    """The substituted POSIX profile exports the socket value."""
    profile = _make_profile(tmp_path, _FAKE_SOCKET)
    actual = _profile_value(profile, _PS_SOCKET_EXPR)
    assert actual == _FAKE_SOCKET, f"expected '{_FAKE_SOCKET}', got '{actual}'"


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="the POSIX branch of the profile does not run on Windows",
)
def test_empty_token_leaves_ssh_auth_sock_unset(tmp_path: Path) -> None:
    """An empty socket token leaves SSH_AUTH_SOCK unset."""
    profile = _make_profile(tmp_path, "")
    actual = _profile_value(profile, _PS_SOCKET_STATE)
    assert actual == "absent", f"expected 'absent', got '{actual}'"


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="the POSIX branch of the profile does not run on Windows",
)
def test_gpg_tty_stays_unset_without_a_terminal(tmp_path: Path) -> None:
    """An unavailable tty leaves GPG_TTY unset."""
    profile = _make_profile(tmp_path, _FAKE_SOCKET)
    actual = _profile_value(profile, _PS_TTY_STATE)
    assert actual == "absent", f"expected 'absent', got '{actual}'"
