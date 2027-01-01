"""Generate the SF Symbols name list from Apple's private framework."""

import re
import tempfile
from collections.abc import Sequence
from pathlib import Path

from nucleus_macos import _support

"""Public API of this module."""
__all__ = ("NAME", "run")

"""The activation step name."""
NAME = "macos-generate-sf-symbols"

"""The framework resources that carry the public and private symbol names."""
_RESOURCES = Path(
    "/System/Library/PrivateFrameworks/SFSymbols.framework/Versions/A/Resources"
)

"""Private bundle keys that are internal placeholders, not symbol names."""
_PLACEHOLDER = re.compile(r"^[0-9A-F]{32}")


def run(argv: Sequence[str]) -> int:
    """Write the sorted, unique symbol names into the USER root's state dir."""
    if len(argv) != 4:
        _support.fail(
            NAME, "usage: macos-generate-sf-symbols <plutil> <grep> <sort> <cmp>"
        )
    plutil = argv[0]
    names = _extract(plutil, _RESOURCES / "CoreGlyphs.bundle")
    names.extend(_extract(plutil, _RESOURCES / "CoreGlyphsPrivate.bundle"))
    unique = sorted({name for name in names if not _PLACEHOLDER.match(name)})

    output_dir = _support.user_root() / "state"
    output_dir.mkdir(parents=True, exist_ok=True)
    output = output_dir / "sf-symbols.txt"
    handle, temporary = tempfile.mkstemp(dir=output_dir, prefix="sf-symbols.")
    try:
        with open(handle, "w", encoding="utf-8", closefd=True) as stream:
            stream.writelines(f"{name}\n" for name in unique)
        _replace_if_changed(Path(temporary), output)
    finally:
        Path(temporary).unlink(missing_ok=True)
    return 0


def _extract(plutil: str, bundle: Path) -> list[str]:
    """Return the raw ``symbols`` keys from one bundle's availability plist."""
    plist = bundle / "Contents/Resources/name_availability.plist"
    completed = _support.capture(
        (plutil, "-extract", "symbols", "raw", "-o", "-", str(plist)),
        label=NAME,
    )
    if completed.returncode != 0:
        _support.fail(NAME, f"failed to read {plist}: {completed.stderr.strip()}")
    return completed.stdout.splitlines()


def _replace_if_changed(temporary: Path, output: Path) -> None:
    """Move the generated list into place unless the bytes already match."""
    if output.exists() and output.read_bytes() == temporary.read_bytes():
        return
    temporary.replace(output)
