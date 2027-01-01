"""``list`` and ``status``: the manifest projection plus the live running set.

The manifest is filtered once per host and once per named id, then each entry
is annotated with the state the hypervisor reported. The tables keep fixed
columns and manifest order, and the JSON document is compact, with ``state``
last so a consumer that appends a field still reads it.
"""

import json
import sys
from collections.abc import Mapping, Sequence

from nucleus_vm import console, context, manifest
from nucleus_vm.manifest import Vm
from nucleus_vm.options import Options
from nucleus_vm.sizes import parse_size

"""Public API of this module."""
__all__ = ("list_vms", "status")

"""The ``list`` table columns, in display order."""
_LIST_COLUMNS = ("NAME", "TYPE", "ENABLED", "STATE", "HOSTS")

"""The ``status`` table columns, in display order."""
_STATUS_COLUMNS = ("NAME", "TYPE", "ENABLED", "STATE", "HOSTS", "CPUS", "RAM")


def list_vms(options: Options) -> int:
    """Print every enabled VM this host can manage, with its runtime state."""
    state = _state(options)
    entries = manifest.host_enabled(state.context.vms, state.context.host)
    if options.json:
        _write_json(entries, state.running)
        return 0
    _row(_LIST_COLUMNS)
    for vm in entries:
        _row(
            (
                vm.name,
                vm.type,
                "true",
                _vm_state(vm.id, state.running),
                ",".join(vm.hosts),
            )
        )
    return 0


def status(options: Options) -> int:
    """Print the named VMs, or every enabled VM this host manages."""
    state = _state(options)
    entries = [
        vm
        for vm in manifest.host_enabled(state.context.vms, state.context.host)
        if not options.arguments or vm.id in options.arguments
    ]
    if options.json:
        _write_json(entries, state.running)
        return 0
    _row(_STATUS_COLUMNS)
    for vm in entries:
        _row(
            (
                vm.name,
                vm.type,
                "true",
                _vm_state(vm.id, state.running),
                ",".join(vm.hosts),
                str(vm.cpus),
                f"{_whole_gigabytes(parse_size(vm.ram))}G",
            )
        )
    return 0


class _State:
    """The resolved context and the running ids one listing reads."""

    __slots__ = ("context", "running")

    def __init__(
        self, resolved: context.Context, running: tuple[str, ...] | None
    ) -> None:
        """Hold the context and the ids the hypervisor reported, or ``None``."""
        self.context = resolved
        self.running = running


def _state(options: Options) -> _State:
    """Resolve the context, then ask the hypervisor which ids are running.

    A failed probe reports one error line and leaves the state unknown rather
    than claiming the guest is stopped.
    """
    resolved = context.build(options)
    try:
        running = manifest.running_ids(resolved.host, platform=sys.platform)
    except console.VmError as error:
        if not error.reported:
            console.error_line(str(error))
        return _State(resolved, None)
    return _State(resolved, running)


def _vm_state(vm_id: str, running: Sequence[str] | None) -> str:
    """Return ``running`` when listed, ``unknown`` when the probe failed."""
    if running is None:
        return "unknown"
    return "running" if vm_id in running else "stopped"


def _whole_gigabytes(ram_bytes: int) -> int:
    """Round bytes to whole decimal gigabytes, half up."""
    return (ram_bytes + 500_000_000) // 1_000_000_000


def _row(values: Sequence[str]) -> None:
    """Print one table row with the fixed column widths.

    ``list`` ends with an unpadded column, while ``status`` pads its last column
    too.
    """
    widths = (20, 12, 10, 8, 8, 8, 10)
    cells = [f"{value:<{widths[index]}}" for index, value in enumerate(values)]
    if len(values) == len(_LIST_COLUMNS):
        # WHY: the list format's final ``%s`` takes no width, unlike status's ``%-10s``.
        cells[-1] = values[-1]
    sys.stdout.write(f"{' '.join(cells)}\n")


def _write_json(entries: Sequence[Vm], running: Sequence[str] | None) -> None:
    """Write the array of manifest entries with ``state`` appended to each."""
    documents = tuple(_with_state(vm, running) for vm in entries)
    sys.stdout.write(json.dumps(documents, separators=(",", ":"), ensure_ascii=False))
    sys.stdout.write("\n")


def _with_state(vm: Vm, running: Sequence[str] | None) -> Mapping[str, object]:
    """Return the raw manifest entry with its runtime state appended.

    The members keep manifest order and ``state`` lands last.
    """
    document: dict[str, object] = dict(vm.document)
    document["state"] = _vm_state(vm.id, running)
    return document
