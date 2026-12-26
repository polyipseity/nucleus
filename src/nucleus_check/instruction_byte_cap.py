"""Verify the combined size of AGENTS.md and scoped instruction files.

The limit covers AGENTS.md plus regular files directly under
.agents/instructions/. The total is graded: at or below 95,000 bytes is OK,
above 95,000 is INFO, above 99,000 is WARNING, and above 100,000 is ERROR.
"""

import sys
from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

"""Public API of this module."""
__all__ = (
    "INFO_ABOVE",
    "LIMIT",
    "WARNING_ABOVE",
    "CapLevel",
    "CapResult",
    "check",
    "main",
)

"""Combined instruction bytes above which the result is informational."""
INFO_ABOVE = 95_000

"""Combined instruction bytes above which the result is a warning."""
WARNING_ABOVE = 99_000

"""Maximum combined instruction byte count."""
LIMIT = 100_000


class CapLevel(StrEnum):
    """The graded verdict of the instruction byte check."""

    OK = "ok"
    INFO = "info"
    WARNING = "warning"
    ERROR = "error"


@dataclass(frozen=True, slots=True)
class CapResult:
    """The graded verdict and the one report line the byte-cap validator produces."""

    level: CapLevel
    """The graded verdict."""

    message: str
    """The report line, naming the total, band detail, or failure."""


def _is_regular(path: Path) -> bool:
    """Return whether ``path`` is a regular file rather than a symlink."""
    return path.is_file() and not path.is_symlink()


def _instruction_files(root: Path) -> tuple[Path, ...]:
    """Return AGENTS.md plus the regular files directly under .agents/instructions/."""
    agents = root / "AGENTS.md"
    instruction_dir = root / ".agents" / "instructions"
    entries: tuple[Path, ...] = ()
    if instruction_dir.is_dir():
        entries = tuple(
            sorted(entry for entry in instruction_dir.iterdir() if _is_regular(entry))
        )
    return (agents, *entries)


def check(root: Path) -> CapResult:
    """Check the instruction files under ``root`` and return the graded verdict."""
    paths = _instruction_files(root)
    missing = [str(path) for path in paths if not _is_regular(path)]
    if missing:
        return CapResult(
            CapLevel.ERROR,
            "instruction byte cap: missing files: " + ", ".join(missing),
        )
    total = sum(len(path.read_bytes()) for path in paths)
    if total > LIMIT:
        return CapResult(
            CapLevel.ERROR,
            f"instruction byte cap: {total} bytes exceeds {LIMIT} bytes",
        )
    if total > WARNING_ABOVE:
        return CapResult(
            CapLevel.WARNING,
            f"instruction byte cap: {total}/{LIMIT} bytes "
            f"(warning: above {WARNING_ABOVE})",
        )
    if total > INFO_ABOVE:
        return CapResult(
            CapLevel.INFO,
            f"instruction byte cap: {total}/{LIMIT} bytes (info: above {INFO_ABOVE})",
        )
    return CapResult(CapLevel.OK, f"instruction byte cap: {total}/{LIMIT} bytes")


def main(argv: Sequence[str] | None = None) -> int:
    """Check the instruction files under the given repo root and report the verdict."""
    arguments = tuple(sys.argv[1:] if argv is None else argv)
    if len(arguments) != 1:
        print("usage: python -m nucleus_check.instruction_byte_cap <repo-root>")
        return 1
    result = check(Path(arguments[0]))
    print(result.message)
    return 1 if result.level is CapLevel.ERROR else 0


if __name__ == "__main__":
    raise SystemExit(main())
