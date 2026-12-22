"""Verify the combined size of AGENTS.md and scoped instruction files.

The hard limit covers AGENTS.md plus regular files directly under
.agents/instructions/. The 95,000-byte soft target is guidance with no check.
"""

import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

"""Public API of this module."""
__all__ = ("LIMIT", "SOFT_TARGET", "CapResult", "check", "main")

"""Maximum combined instruction byte count."""
LIMIT = 100_000

"""Soft target for the combined instruction byte count, with no check."""
SOFT_TARGET = 95_000


@dataclass(frozen=True, slots=True)
class CapResult:
    """The verdict and the one report line the byte-cap validator produces."""

    ok: bool
    """Whether the instruction tree is within the hard limit."""

    message: str
    """The report line, naming the total or the failure."""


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
    """Check the instruction files under ``root`` and return the verdict line."""
    paths = _instruction_files(root)
    missing = [str(path) for path in paths if not _is_regular(path)]
    if missing:
        return CapResult(
            False, "instruction byte cap: missing files: " + ", ".join(missing)
        )
    total = sum(len(path.read_bytes()) for path in paths)
    if total > LIMIT:
        return CapResult(
            False, f"instruction byte cap: {total} bytes exceeds {LIMIT} bytes"
        )
    return CapResult(True, f"instruction byte cap: {total}/{LIMIT} bytes")


def main(argv: Sequence[str] | None = None) -> int:
    """Check the instruction files under the given repo root and report the total."""
    arguments = tuple(sys.argv[1:] if argv is None else argv)
    if len(arguments) != 1:
        print("usage: python -m nucleus_check.instruction_byte_cap <repo-root>")
        return 1
    result = check(Path(arguments[0]))
    print(result.message)
    return 0 if result.ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
