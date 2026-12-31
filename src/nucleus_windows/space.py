"""The Windows system-drive free-space adapter for the shared space policy."""

import os
import re
import sys

from nucleus.core import output, process, stream
from nucleus.core import space as core_space

"""Public API of this module."""
__all__ = (
    "SpaceCheckError",
    "check_system_drive",
    "system_drive_free_bytes",
)

"""The label the hidden probe child carries."""
_LABEL = "health"


class SpaceCheckError(RuntimeError):
    """Raised when the system drive is missing, unreadable, or below the floor."""


def system_drive_free_bytes(
    drive: str, *, report: stream.Report | None = None, stage: str = "rebuild"
) -> int:
    """Return one drive's FreeSpace bytes from ``Win32_LogicalDisk``."""
    drive = _require_drive(drive)
    script = (
        "(Get-CimInstance -ClassName Win32_LogicalDisk "
        f"-Filter \"DeviceID='{drive}'\").FreeSpace"
    )
    completed = stream.run(
        (process.executable("powershell"), "-NoProfile", "-Command", script),
        display=stream.Display.HIDDEN,
        reason=stream.HiddenReason.BACKGROUND,
        label=_LABEL,
        check=False,
        report=report,
        stage=stage,
    )
    if not completed.ok:
        raise SpaceCheckError(
            f"Win32_LogicalDisk query failed for drive '{drive}' "
            f"(exit {completed.returncode}): {completed.stderr.strip()}"
        )
    text = completed.stdout.strip()
    try:
        return int(text)
    except ValueError as error:
        raise SpaceCheckError(
            f"Win32_LogicalDisk returned no FreeSpace for drive '{drive}': '{text}'"
        ) from error


def check_system_drive(
    min_free_bytes: int, *, report: stream.Report | None = None, stage: str = "rebuild"
) -> None:
    """Require the system drive's free space to meet the policy floor."""
    if min_free_bytes == 0:
        output.emit(
            _LABEL,
            "disk space check disabled by --min-free-bytes 0",
            level=None,
            palette=output.palette(),
            stdout=sys.stdout,
            stderr=sys.stderr,
        )
        return
    try:
        drive = os.environ["SystemDrive"]
    except KeyError as error:
        raise SpaceCheckError(
            "SystemDrive is unset; cannot check system-drive free space"
        ) from error
    if not drive.strip():
        raise SpaceCheckError(
            "SystemDrive is unset; cannot check system-drive free space"
        )
    free = system_drive_free_bytes(drive, report=report, stage=stage)
    if free < min_free_bytes:
        raise SpaceCheckError(
            f"insufficient disk space on system drive '{drive}': "
            f"{core_space.size_text(free)} free, "
            f"requires {core_space.size_text(min_free_bytes)}"
        )


def _require_drive(drive: str) -> str:
    """Validate a Windows drive letter before PowerShell interpolation."""
    if re.fullmatch(r"[A-Za-z]:", drive) is None:
        raise SpaceCheckError(
            f"invalid SystemDrive '{drive}': expected a drive letter like 'C:'"
        )
    return drive
