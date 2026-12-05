"""Cap battery charging so a mostly-docked machine does not sit at 100 %.

WHY a sysfs attribute: Linux exposes the cap as a plain file, so no vendor
daemon has to be installed. Hardware without it cannot cap charge, which is
reported rather than failed. The resume level stays below the ceiling so the
pack is not recharged after every 1 % discharge.
"""

from collections.abc import Sequence
from pathlib import Path

from nucleus_nixos import _support

"""Public API of this module."""
__all__ = ("END_THRESHOLD", "NAME", "START_THRESHOLD", "run")

"""The activation step name."""
NAME = "nixos-configure-charge-limit"

"""The charge ceiling, in percent."""
END_THRESHOLD = 80

"""The resume level, in percent."""
START_THRESHOLD = 75


def _write_threshold(path: Path, value: int) -> None:
    """Write ``value`` to ``path`` and prove the firmware kept it.

    WHY the read-back: firmware that rejects or clamps the request keeps the old
    value, and a silent no-op would report the limit as converged.
    """
    try:
        path.write_text(f"{value}\n", encoding="utf-8")
    except OSError as cause:
        _support.fail(NAME, f"failed to write '{value}' to {path} ({cause}).")
    try:
        raw = path.read_text(encoding="utf-8")
    except OSError as cause:
        _support.fail(
            NAME, f"failed to read back {path} after writing '{value}' ({cause})."
        )
    current, separator, _rest = raw.partition("\n")
    # WHY no separator: the shell's `read -r` reports EOF for an unterminated
    # line, which is how /dev/null and a truncated attribute both surface.
    if not separator:
        _support.fail(NAME, f"failed to read back {path} after writing '{value}'.")
    if current != str(value):
        _support.fail(NAME, f"{path} kept '{current}' instead of '{value}'.")


def run(argv: Sequence[str]) -> int:
    """Set the ceiling and resume level on every supporting battery."""
    # WHY the argument is required: a bare manual run must not fall back to the
    # real sysfs class, where a write touches the host's own hardware.
    if not argv:
        _support.fail(NAME, f"usage: {NAME} <power_supply_root>")
    root = Path(argv[0])
    if not root.is_dir():
        _support.fail(NAME, f"power supply root '{root}' does not exist.")
    batteries = 0
    present: list[str] = []
    for battery in sorted(root.glob("BAT*")):
        if not battery.is_dir():
            continue
        present.append(battery.name)
        end_path = battery / "charge_control_end_threshold"
        if not end_path.exists():
            continue
        batteries += 1
        # WHY this order: the kernel rejects a resume level above the ceiling.
        _write_threshold(end_path, END_THRESHOLD)
        start_path = battery / "charge_control_start_threshold"
        if start_path.exists():
            _write_threshold(start_path, START_THRESHOLD)
    # WHY two messages: "no battery here" and "batteries without the attribute"
    # have different causes, and one message for both names the wrong one.
    if not present:
        _support.notice(
            NAME,
            f"no battery (BAT*) is present under {root}; the charge limit is "
            "not supported on this hardware.",
        )
    elif batteries == 0:
        _support.notice(
            NAME,
            "charge_control_end_threshold is missing from every battery supply "
            f"under {root} ({', '.join(present)}); the charge limit is not "
            "supported on this hardware.",
        )
    return 0
