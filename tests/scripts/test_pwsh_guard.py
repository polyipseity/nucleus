"""The PowerShell version floor guard's pass, failure, and sweep behavior."""

import re
from pathlib import Path

from tests.scripts_support import REPO_ROOT, capture, require_tool

"""Public API of this test module (empty)."""
__all__ = ()

"""The PowerShell floor guard library under test."""
_GUARD = REPO_ROOT / "src/scripts/lib/pwsh-guard.ps1"

"""Libraries and loaders explicitly exempt from carrying a standalone guard."""
_EXEMPT = frozenset(
    {
        "src/scripts/lib/pwsh-guard.ps1",
        "src/scripts/lib/python-handover.ps1",
        "src/scripts/tests/test-lib.ps1",
    }
)


def _ps_quote(value: str) -> str:
    """Return ``value`` as a single-quoted PowerShell string."""
    return "'" + value.replace("'", "''") + "'"


def _guard_command(minimum: str) -> str:
    """Return the pwsh command that loads the guard and asserts ``minimum``."""
    return (
        f". {_ps_quote(str(_GUARD))}; "
        f"Assert-NucleusPowerShell -Minimum {_ps_quote(minimum)}"
    )


def test_guard_passes_when_requirement_is_met() -> None:
    """A satisfied floor lets the guard return normally."""
    pwsh = require_tool("pwsh")
    completed = capture((pwsh, "-NoProfile", "-Command", _guard_command("7.0")))
    output = completed.stdout + completed.stderr
    assert completed.returncode == 0, output


def test_guard_fails_with_remediation_when_unmet() -> None:
    """An unmet floor exits 1 and prints the version and remediation hint."""
    pwsh = require_tool("pwsh")
    completed = capture((pwsh, "-NoProfile", "-Command", _guard_command("99.0")))
    text = completed.stdout + completed.stderr
    assert completed.returncode == 1, f"code={completed.returncode} output={text}"
    assert re.search(r"PowerShell >= 99\.0", text), text
    assert "pwsh" in text.lower(), text
    assert re.search(r"remediation|install|rerun", text, re.IGNORECASE), text


def test_every_directly_invocable_script_is_guarded_or_exempt() -> None:
    """Top-level and nested scripts under ``scripts`` carry the floor guard."""
    files: list[Path] = [
        path for path in (REPO_ROOT / "scripts").glob("*.ps1") if path.is_file()
    ]
    files.extend(
        path for path in (REPO_ROOT / "src/scripts").rglob("*.ps1") if path.is_file()
    )
    unguarded: list[str] = []
    for path in files:
        rel = path.relative_to(REPO_ROOT).as_posix()
        if rel in _EXEMPT:
            continue
        if "Assert-NucleusPowerShell" not in path.read_text(encoding="utf-8"):
            unguarded.append(rel)
    assert unguarded == [], f"unguarded scripts: {sorted(unguarded)}"
