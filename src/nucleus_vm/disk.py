"""Reading, creating, and resizing the QCOW2 images the VM tree holds.

``qemu-img`` is the only writer of image metadata, so every probe and every
resize goes through it. A probe that cannot read an image is reported, never
read as an empty image.
"""

import json
from collections.abc import Mapping
from pathlib import Path
from typing import cast

from nucleus.core import jsonio, stream
from nucleus.core.identity import VM
from nucleus_vm import console, tools

"""Public API of this module."""
__all__ = ("create", "read_info", "resize", "validate", "virtual_size")

"""The label every VM child line carries."""
_LABEL = VM.name


def read_info(path: Path) -> Mapping[str, jsonio.JSON] | None:
    """Return ``qemu-img info`` for ``path``, or ``None`` when it cannot read it."""
    completed = stream.run(
        ("qemu-img", "info", "--output=json", str(path)),
        display=stream.Display.HIDDEN,
        reason=stream.HiddenReason.PROTOCOL,
        label=_LABEL,
        check=False,
    )
    output = completed.stdout.strip()
    if not output:
        return None
    try:
        document = json.loads(output)
    except json.JSONDecodeError:
        return None
    if not isinstance(document, Mapping):
        return None
    return cast("Mapping[str, jsonio.JSON]", document)


def virtual_size(path: Path) -> int:
    """Return the image's virtual size in bytes.

    Raises:
        VmError: When qemu-img cannot read the image or reports no integer size.
    """
    tools.require("qemu-img")
    info = read_info(path)
    if info is None:
        console.error(f"qemu-img could not read image: {path}")
    size = info.get("virtual-size")
    if isinstance(size, bool) or not isinstance(size, int):
        console.error(f"qemu-img reported no virtual size for {path}")
    return size


def validate(path: Path, label: str, min_size: int) -> bool:
    """Return whether ``path`` is a non-empty QCOW2 at least ``min_size`` bytes.

    Every failure writes one error line and returns ``False`` so callers can
    decide whether to continue with the invalid disk.
    """
    if not path.is_file():
        console.error_line(f"{label} not found: {path}")
        return False
    if path.stat().st_size <= 0:
        console.error_line(f"{label} is empty or unreadable: {path}")
        return False
    if tools_present():
        info = read_info(path)
        if info is None:
            console.error_line(f"qemu-img could not read {label}: {path}")
            return False
        image_format = info.get("format")
        if image_format != "qcow2":
            console.error_line(
                f"{label} has unexpected format '{_display(image_format)}', "
                f"expected qcow2: {path}"
            )
            return False
        size = info.get("virtual-size")
        if isinstance(size, bool) or not isinstance(size, int) or size < min_size:
            console.error_line(
                f"{label} virtual size is too small, {_display(size)} bytes, "
                f"minimum {min_size}: {path}"
            )
            return False
    return True


def create(path: Path, backing: Path) -> None:
    """Create ``path`` as a QCOW2 overlay backed by ``backing``.

    Raises:
        VmError: When qemu-img refuses to create the overlay.
    """
    completed = stream.run(
        (
            "qemu-img",
            "create",
            "-f",
            "qcow2",
            "-b",
            str(backing),
            "-F",
            "qcow2",
            str(path),
        ),
        display=stream.Display.LIVE,
        label=_LABEL,
        check=False,
    )
    if not completed.ok:
        console.error(f"failed to create data disk: {path}")


def resize(path: Path, size: int, *, shrink: bool) -> None:
    """Resize ``path`` to ``size`` bytes, passing ``--shrink`` only when asked.

    Raises:
        VmError: When qemu-img refuses the resize.
    """
    argv = ["qemu-img", "resize"]
    if shrink:
        argv.append("--shrink")
    argv.append(str(path))
    argv.append(str(size))
    completed = stream.run(
        tuple(argv),
        display=stream.Display.LIVE,
        label=_LABEL,
        check=False,
    )
    if not completed.ok:
        console.error(f"failed to resize {path} to {size} bytes")


def tools_present() -> bool:
    """Return whether ``qemu-img`` is on ``PATH``."""
    return tools.which("qemu-img")


def _display(value: jsonio.JSON | None) -> str:
    """Return ``value`` as display text; null and unsupported types render empty."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, str):
        return value
    return ""
