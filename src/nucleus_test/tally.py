"""Judging one suite by the tally line it prints, not only by its exit status.

The runner sees only an exit status, so a suite that exits early, or calls
``finish_tests`` from a branch it never reaches, looks exactly like one that
passed. Every suite sourced from the shell test library ends with a
``# nucleus-tally passed=N failed=N`` line, and this module is the checker that
``test-lib.sh`` carried: a suite that does not source the library has no tally
and is exempt.
"""

import re
from pathlib import Path

"""Public API of this module."""
__all__ = ("check",)

"""The line a suite prints once, at the end of its run."""
_TALLY = re.compile(r"^# nucleus-tally ")

"""The source line that enrols a suite in the tally contract."""
_SOURCES_LIBRARY = re.compile(r"^[ \t]*\.[ \t].*test-lib\.sh")


def check(suite: Path, capture: Path, status: int) -> str | None:
    """Return why ``suite`` did not pass, or ``None`` when its capture agrees with it.

    A suite that never sources the library is exempt, because nothing promised
    it would tally. Otherwise the capture must hold exactly one tally line, the
    failure count it reports must agree with the exit status, and a non-zero
    count is itself the reason, so the runner can name the suite in its failure
    list even when the suite exited 0.
    """
    if not _enrolled(suite):
        return None
    if not capture.is_file():
        return f"no output captured (exit {status})"
    try:
        text = capture.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return f"no output captured (exit {status})"
    tallies = [line for line in text.splitlines() if _TALLY.match(line)]
    if not tallies:
        return f"crashed before tally (exit {status})"
    if len(tallies) > 1:
        return f"duplicate tally (exit {status}, found {len(tallies)})"
    failed = _failed(tallies[0])
    if failed is None:
        return f"malformed tally '{tallies[0]}' (exit {status})"
    if failed > 0 and status == 0:
        return f"tally reports {failed} failed but the suite exited 0"
    if failed == 0 and status != 0:
        return f"tally reports no failures but the suite exited {status}"
    if failed > 0:
        return f"tally reports {failed} failed"
    return None


def _enrolled(suite: Path) -> bool:
    """Return whether ``suite`` sources the shell test library."""
    try:
        text = suite.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False
    return any(_SOURCES_LIBRARY.match(line) for line in text.splitlines())


def _failed(tally: str) -> int | None:
    """Return the failure count ``tally`` reports, or ``None`` when it reports none.

    ``test-lib.sh`` read the field as ``${_tally##*failed=}`` then up to the next
    space, which is a count only when the field is digits.
    """
    tail = tally.split("failed=", 1)
    if len(tail) != 2:
        return None
    field = tail[1].split(" ", 1)[0]
    return int(field) if field.isdigit() else None
