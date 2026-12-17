"""Verify the combined size of AGENTS.md and scoped instruction files.

The hard limit covers AGENTS.md plus regular files directly under
.agents/instructions/. The 95,000-byte soft target is guidance with no check.
"""

import sys
from pathlib import Path

"""Public API of this module."""
__all__ = ("LIMIT", "SOFT_TARGET", "main")

"""Maximum combined instruction byte count."""
LIMIT = 100_000

"""Soft target for the combined instruction byte count, with no check."""
SOFT_TARGET = 95_000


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


def main() -> int:
    """Check the instruction files under the given repo root and report the total."""
    if len(sys.argv) != 2:
        print("usage: instruction-byte-cap.py <repo-root>")
        return 1
    root = Path(sys.argv[1])
    paths = _instruction_files(root)
    missing = [str(path) for path in paths if not _is_regular(path)]
    if missing:
        print("instruction byte cap: missing files: " + ", ".join(missing))
        return 1
    total = sum(len(path.read_bytes()) for path in paths)
    if total > LIMIT:
        print(f"instruction byte cap: {total} bytes exceeds {LIMIT} bytes")
        return 1
    print(f"instruction byte cap: {total}/{LIMIT} bytes")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
