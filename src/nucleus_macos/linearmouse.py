"""Point LinearMouse's runtime config files at the overlay-selected source."""

from collections.abc import Sequence
from pathlib import Path

from nucleus_macos import _support

"""Public API of this module."""
__all__ = ("NAME", "run")

"""The activation step name."""
NAME = "macos-configure-linearmouse"

"""The two directories LinearMouse reads its config from."""
_CONFIG_DIRS = (
    Path(".config/linearmouse"),
    Path("Library/Application Support/linearmouse"),
)


def run(argv: Sequence[str]) -> int:
    """Link both LinearMouse config locations to the source passed as argv[0]."""
    if len(argv) != 1:
        _support.fail(NAME, "usage: macos-configure-linearmouse <source>")
    source = Path(argv[0])
    for relative in _CONFIG_DIRS:
        directory = _support.home() / relative
        directory.mkdir(parents=True, exist_ok=True)
        link = directory / "linearmouse.json"
        if link.is_symlink() or link.exists():
            link.unlink()
        link.symlink_to(source)
    return 0
