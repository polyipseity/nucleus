"""``start`` and ``stop``: one dispatch per host backend, owned here.

Setup writes ``scripts/start-<id>`` and ``scripts/stop-<id>`` as stubs that run
``nucleus vm start`` and ``nucleus vm stop``, so this module is the only
implementation of every backend: Tart, UTM, libvirt, and QEMU. Every start path
replaces this process with the backend, so it keeps the terminal, signals, and
exit status.
"""

import os
import platform
import sys
from typing import NoReturn

from nucleus.core import process, stream
from nucleus.core.identity import VM
from nucleus_vm import android_qemu, console, context, manifest, qemu_windows, tools
from nucleus_vm.manifest import Vm
from nucleus_vm.options import Options

"""Public API of this module."""
__all__ = ("start", "stop")

"""Where UTM installs itself, which decides whether ``utmctl`` is usable."""
_UTMCTL = "utmctl"

"""The label every VM child line carries."""
_LABEL = VM.name

"""The scan ``_windows_qemu_pids`` runs: one ``pid command line`` row per QEMU."""
_WINDOWS_SCAN = (
    "Get-CimInstance -ClassName Win32_Process "
    "-Filter \"Name LIKE 'qemu-system-%'\" | "
    'ForEach-Object { "$($_.ProcessId) $($_.CommandLine)" }'
)


def start(options: Options) -> int:
    """Start one VM through the backend this host runs.

    Returns 0 after starting without a console to own; every other path replaces
    this process, so nothing here reports a status.
    """
    resolved = context.build(options)
    vm = _one_vm(options, resolved, "start requires a VM name")
    match sys.platform:
        case "darwin":
            _start_macos(resolved, vm)
        case "linux":
            _start_linux(vm)
        case "win32":
            _start_windows(resolved, vm)
        case other:
            console.error(f"cannot start '{vm.id}' on platform {other}")
    return 0


def stop(options: Options) -> int:
    """Stop one VM through the backend this host runs."""
    resolved = context.build(options)
    vm = _one_vm(options, resolved, "stop requires a VM name")
    match sys.platform:
        case "darwin":
            _stop_macos(vm)
        case "linux":
            _stop_linux(vm.id)
        case "win32":
            _stop_windows(vm)
        case other:
            console.error(f"cannot stop '{vm.id}' on platform {other}")
    return 0


def _one_vm(options: Options, resolved: context.Context, message: str) -> Vm:
    """Return the single VM the line names, or abandon the run."""
    if not options.arguments:
        console.error(message)
    return manifest.require(resolved.vms, options.arguments[0])


def _start_macos(resolved: context.Context, vm: Vm) -> None:
    """Start a Tart guest, or a UTM guest through ``utmctl`` or its bundle.

    UTM names a VM by its display name and its bundle by the id, so the two
    commands take different spellings of the same guest. ``utmctl`` starts the
    guest without taking over this process, so this path returns.
    """
    if vm.type == "macOS":
        tools.require("tart")
        expose = ",".join(
            f"{forward.host_port}:{forward.guest_port}" for forward in vm.port_forwards
        )
        _exec(
            (
                "tart",
                "run",
                "--net-softnet",
                "--net-softnet-allow=0.0.0.0/0",
                "--net-softnet-expose",
                expose,
                vm.id,
            )
        )
    if tools.which(_UTMCTL):
        completed = stream.run(
            (_UTMCTL, "start", vm.name),
            display=stream.Display.LIVE,
            label=_LABEL,
            check=False,
        )
        if completed.ok:
            return
        console.warn(
            f"{_UTMCTL} start failed for {vm.name}, opening the bundle instead"
        )
    bundle = resolved.vm_dir / f"{vm.id}.utm"
    if bundle.is_dir():
        _exec(("open", str(bundle)))
    console.error(
        f"cannot start '{vm.id}': utmctl is not on PATH and there is no "
        f"UTM bundle at {bundle}"
    )


def _start_linux(vm: Vm) -> None:
    """Start a libvirt guest, then open a console when ``virt-viewer`` exists."""
    tools.require("virsh")
    completed = stream.run(
        ("virsh", "start", vm.id),
        display=stream.Display.LIVE,
        label=_LABEL,
        check=False,
    )
    if not completed.ok:
        console.warn(f"virsh start failed, VM may already be running: {vm.id}")
    if tools.which("virt-viewer"):
        _exec(("virt-viewer", "--connect", "qemu:///system", vm.id))
    console.say(f"VM started: {vm.id}")
    console.say("install virt-viewer to open a console automatically")


def _start_windows(resolved: context.Context, vm: Vm) -> NoReturn:
    """Start a Windows host guest under QEMU, Android or otherwise."""
    if vm.type == "Android":
        console.say(f"starting Android VM '{vm.id}' under QEMU...")
        _exec(android_qemu.arguments(vm, vm_dir=resolved.vm_dir))
    console.say(f"starting Windows guest '{vm.id}' under QEMU...")
    _exec(
        qemu_windows.arguments(vm, vm_dir=resolved.vm_dir, machine=platform.machine())
    )


def _stop_macos(vm: Vm) -> NoReturn:
    """Stop a Tart guest or a UTM guest through the command each one exposes."""
    if vm.type == "macOS":
        tools.require("tart")
        _exec(("tart", "stop", vm.id))
    tools.require(_UTMCTL)
    _exec((_UTMCTL, "stop", vm.name))


def _stop_linux(vm_id: str) -> None:
    """Ask libvirt for an ACPI shutdown, and destroy only a guest that refuses."""
    tools.require("virsh")
    # WHY: the shutdown child's own stderr is discarded because the warning
    # below is the report; a failure is never silent.
    completed = stream.run(
        ("virsh", "shutdown", vm_id),
        display=stream.Display.LIVE,
        label=_LABEL,
        check=False,
    )
    if completed.ok:
        console.say(f"ACPI shutdown signal sent to '{vm_id}'")
        return
    console.warn("virsh shutdown failed, trying virsh destroy...")
    _exec(("virsh", "destroy", vm_id))


def _stop_windows(vm: Vm) -> None:
    """Terminate the QEMU process whose guest-agent pipe names ``vm``."""
    pids = _windows_qemu_pids(vm.id)
    if not pids:
        console.warn(f"no running QEMU process found for VM: {vm.id}")
        return
    console.say(f"stopping QEMU process for VM: {vm.id}")
    for pid in pids:
        _terminate(pid, vm.id)


def _windows_qemu_pids(vm_id: str) -> tuple[str, ...]:
    """Return the pids of the QEMU processes whose command line names ``vm_id``.

    The guest-agent pipe carries the id and no other QEMU argument does, so it is
    the match key. Windows has no ``ps``: ``Win32_Process`` rows carry the same
    pid and command line through CIM, as ``nucleus_cloud`` reads rclone's.
    """
    completed = stream.run(
        (process.executable("pwsh"), "-NoProfile", "-Command", _WINDOWS_SCAN),
        display=stream.Display.HIDDEN,
        reason=stream.HiddenReason.PROTOCOL,
        label=_LABEL,
        check=False,
    )
    pids: list[str] = []
    for line in completed.stdout.splitlines():
        fields = line.split()
        if fields and f"qga-{vm_id}" in line:
            pids.append(fields[0])
    return tuple(pids)


def _terminate(pid: str, vm_id: str) -> None:
    """Terminate one QEMU process, reporting a failure as one error line.

    Raises:
        VmError: When the process could not be stopped.
    """
    completed = stream.run(
        (
            process.executable("pwsh"),
            "-NoProfile",
            "-Command",
            f"Stop-Process -Id {pid} -Force",
        ),
        display=stream.Display.LIVE,
        label=_LABEL,
        check=False,
    )
    if not completed.ok:
        console.error(f"failed to stop QEMU process {pid} for VM: {vm_id}")


def _exec(argv: tuple[str, ...]) -> NoReturn:
    """Replace this process with ``argv`` resolved on ``PATH``.

    The streams are flushed first: ``exec`` replaces the process without
    unwinding Python's buffered writers, so an unflushed line would vanish.
    """
    sys.stdout.flush()
    sys.stderr.flush()
    os.execvp(argv[0], list(argv))
