"""Enforce that tracked source spells privilege handling only through approved surfaces.

The repository policy centralizes privilege escalation in ``nucleus.core.sudo``,
the platform launchers, and the explicitly approved external surfaces. This test
scans tracked files under ``src/`` and ``scripts/`` for banned spellings and
requires every occurrence to match an explicit path and spelling allowlist entry
with a documented rationale.
"""

import re
import subprocess
from collections.abc import Mapping, Sequence
from typing import NamedTuple

from tests.scripts_support import REPO_ROOT, require_tool

"""Public API of this test module (empty)."""
__all__ = ()

"""The banned privilege spellings and the pattern that detects each one."""
_BANNED: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("sudo -n", re.compile(r"(?<![\w-])sudo\s+-n")),
    ("sudo tuple", re.compile(r"([\"'])sudo\1\s*,\s*([\"'])-n\2")),
    ("--sudo-prefix", re.compile(r"--sudo-prefix")),
    ("NUCLEUS_PRIVILEGE_COMMAND", re.compile(r"NUCLEUS_PRIVILEGE_COMMAND")),
    ("-Verb RunAs", re.compile(r"-\s*Verb\s+RunAs", re.IGNORECASE)),
    ("ShellExecuteExW", re.compile(r"ShellExecuteExW")),
    ('"runas"', re.compile(r"[\"']runas[\"']", re.IGNORECASE)),
    ("/usr/bin/sudo", re.compile(r"/usr/bin/sudo")),
)


class _AllowEntry(NamedTuple):
    """An allowlist entry pairing a path with permitted spellings and a rationale."""

    path: str
    spellings: tuple[str, ...]
    rationale: str


"""The explicit path and spelling allowlist with one rationale per entry."""
_ALLOWLIST: tuple[_AllowEntry, ...] = (
    _AllowEntry(
        "src/nucleus/core/sudo.py",
        ("sudo -n", "sudo tuple"),
        "Single central sudo-prefix definition (SUDO_PREFIX) and strict-mode environment policy; its module docstring and tuple definition name the fixed noninteractive spelling the module executes.",
    ),
    _AllowEntry(
        "src/nucleus_windows/privilege.py",
        (),
        "Approved Windows privilege and console probe definitions shared by Windows-only commands; no banned privilege spelling currently occurs here and none is permitted until reviewed.",
    ),
    _AllowEntry(
        "src/nucleus_windows/entry.py",
        ("ShellExecuteExW", '"runas"'),
        "Approved interactive Windows UAC entrypoint; the gated _elevate path is the single approved ShellExecuteExW and runas call that relaunches this same entry.",
    ),
    _AllowEntry(
        "src/nucleus_bootstrap/windows.py",
        ("-Verb RunAs",),
        "Approved gated bootstrap Windows UAC entrypoint; _install_payload relaunches only its own payload elevated after the privilege gate.",
    ),
    _AllowEntry(
        "src/nucleus_macos/_support.py",
        ("/usr/bin/sudo",),
        "Approved external root privilege-drop; SUDO is the fixed /usr/bin/sudo used with -H -u to drop from root to the target session user, never a prompt or escalation path.",
    ),
    _AllowEntry(
        "src/nucleus_macos/charge_limit.py",
        ("/usr/bin/sudo",),
        "Approved external root privilege-drop; charge-limit writes drop from root to the console user through /usr/bin/sudo without requesting escalation.",
    ),
    _AllowEntry(
        "src/nucleus_macos/host/services/default.nix",
        ("/usr/bin/sudo",),
        "Approved external root privilege-drop; the services menu activation passes /usr/bin/sudo as the fixed drop-to-service-user tool, not an escalation prompt.",
    ),
    _AllowEntry(
        "src/nucleus_windows/hermes_config.py",
        (),
        "Approved external Hermes configuration surface; no banned privilege spelling currently occurs here and none is permitted until reviewed.",
    ),
    _AllowEntry(
        "src/nucleus_integrations/menu_bar.py",
        ("/usr/bin/sudo",),
        "Approved external root privilege-drop to the console user; both /usr/bin/sudo sites run after launchctl asuser with -H -u from a root activation and pin empty stdin, so they drop privileges and cannot prompt or escalate.",
    ),
)


def _line_number(text: str, offset: int) -> int:
    """Return the one-indexed line number containing ``offset``."""
    return text.count("\n", 0, offset) + 1


def _is_allowed(path: str, spelling: str, allowlist: Sequence[_AllowEntry]) -> bool:
    """Return whether ``spelling`` is allowed on ``path`` by ``allowlist``."""
    return any(
        entry.path == path and spelling in entry.spellings for entry in allowlist
    )


def _violations(
    files: Mapping[str, str],
    allowlist: Sequence[_AllowEntry],
) -> list[str]:
    """Return path:line:spelling violations for unapproved banned source matches."""
    violations: list[str] = []
    for path, text in files.items():
        matches = sorted(
            (
                (_line_number(text, match.start()), spelling)
                for spelling, pattern in _BANNED
                if not _is_allowed(path, spelling, allowlist)
                for match in pattern.finditer(text)
            )
        )
        violations.extend(f"{path}:{line}: {spelling}" for line, spelling in matches)
    return violations


def test_scanner_rejects_synthetic_unapproved_banned_spellings() -> None:
    """Every banned spelling in synthetic unapproved content is rejected."""
    synthetic = (
        "sudo -n true\n"
        "command --sudo-prefix=/x\n"
        "NUCLEUS_PRIVILEGE_COMMAND\n"
        "Start-Process -Verb RunAs powershell\n"
        "ShellExecuteExW(info)\n"
        'info.lpVerb = "runas"\n'
        'SUDO = "/usr/bin/sudo"\n'
        'argv = ("sudo", "-n")\n'
        "argv = ['sudo', '-n']\n"
        'argv = ("sudo", "config")'
    )

    violations = _violations({"src/unapproved.py": synthetic}, ())

    assert violations == [
        "src/unapproved.py:1: sudo -n",
        "src/unapproved.py:2: --sudo-prefix",
        "src/unapproved.py:3: NUCLEUS_PRIVILEGE_COMMAND",
        "src/unapproved.py:4: -Verb RunAs",
        "src/unapproved.py:5: ShellExecuteExW",
        'src/unapproved.py:6: "runas"',
        "src/unapproved.py:7: /usr/bin/sudo",
        "src/unapproved.py:8: sudo tuple",
        "src/unapproved.py:9: sudo tuple",
    ]


def test_allowlist_entries_have_paths_and_rationales() -> None:
    """Every allowlist entry names an existing path and a documented rationale."""
    known = {spelling for spelling, _ in _BANNED}
    for entry in _ALLOWLIST:
        assert entry.path
        assert (REPO_ROOT / entry.path).is_file()
        assert entry.rationale.strip()
        assert set(entry.spellings) <= known
        assert all(spelling.strip() for spelling in entry.spellings)


def test_tracked_source_has_no_unapproved_privilege_spellings() -> None:
    """Tracked src/ and scripts/ files use only allowlisted privilege spellings."""
    git = require_tool("git")
    completed = subprocess.run(
        [git, "-C", str(REPO_ROOT), "ls-files", "-z", "--", "src", "scripts"],
        capture_output=True,
        check=False,
    )
    if completed.returncode != 0:
        raise AssertionError(
            f"git ls-files failed with status {completed.returncode}: "
            f"{completed.stderr.decode('utf-8')}"
        )
    raw_paths = completed.stdout.decode("utf-8").split("\0")
    paths = tuple(path for path in raw_paths if path)
    if not paths:
        raise AssertionError("git ls-files returned no tracked src/ or scripts/ files")
    files = {path: (REPO_ROOT / path).read_text(encoding="utf-8") for path in paths}

    violations = _violations(files, _ALLOWLIST)

    assert violations == []
