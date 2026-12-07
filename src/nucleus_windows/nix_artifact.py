"""The stale symlinks a ``nix build`` leaves at the repository root.

``nix build``, ``nix run ... -o result``, and ``nixos-generators`` all write a
symlink named ``result`` or ``result-*`` beside the checkout. They are output
aliases, not artifacts: a real file or directory of that name belongs to
somebody and is reported and kept.

Only the symlink is removed, and through the shared recoverable deletion
transport, so a mistaken removal is still recoverable.
"""

from collections.abc import Iterable
from pathlib import Path

from nucleus_gc import deletion

"""Public API of this module."""
__all__ = ("clear", "stale")

"""The names ``nix`` writes an output alias under."""
_PATTERNS = ("result", "result-*")


def stale(root: Path) -> tuple[Path, ...]:
    """Return the output-alias symlinks below ``root``, in sorted order.

    A ``result`` entry that is not a symlink is somebody's file, so it is not
    returned, and neither is one that cannot be inspected.
    """
    found: list[Path] = []
    for pattern in _PATTERNS:
        for path in _entries(root, pattern):
            if path.is_symlink():
                found.append(path)
    return tuple(sorted(found))


def clear(root: Path) -> tuple[Path, ...]:
    """Remove every output-alias symlink below ``root`` and return what left.

    The recoverable transport decides whether each removal happened, so the
    answer names only the symlinks that are actually gone.
    """
    removed: list[Path] = []
    for path in stale(root):
        if deletion.remove(path):
            removed.append(path)
    return tuple(removed)


def _entries(root: Path, pattern: str) -> Iterable[Path]:
    """Yield the entries below ``root`` whose name matches ``pattern``.

    A root that does not exist holds no aliases, and one that cannot be read is
    a broken checkout rather than an absent alias, so only the first is empty.
    """
    if pattern == "result":
        candidate = root / "result"
        return (candidate,) if candidate.exists() or candidate.is_symlink() else ()
    # WHY: ``result-*`` is a glob, and ``Path.glob`` is the only reader that
    # applies the same match rule without shelling out.
    return root.glob(pattern)
