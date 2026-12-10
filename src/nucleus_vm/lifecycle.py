"""``start`` and ``stop``: the generated script first, the hypervisor second.

Setup writes ``scripts/start-<id>.sh`` and ``scripts/stop-<id>.sh`` with the
hypervisor-specific launch options, so the shell ran those scripts when they
existed and only fell back to a direct hypervisor call for a VM setup had not
provisioned yet. The port replaces itself with the same child, so the script
owns the terminal, the signals, and the exit status exactly as before.
"""

import os
import shutil
import sys
from pathlib import Path
from typing import NoReturn

from nucleus.core import process
from nucleus_vm import android_qemu, console, context, manifest, tools
from nucleus_vm.manifest import Vm
from nucleus_vm.options import Options

"""Public API of this module."""
__all__ = ("start", "stop")


def start(options: Options) -> NoReturn:
    """Start one VM, through its generated script when setup wrote one.

    Every path replaces this process or abandons it, so nothing here returns.
    """
    resolved = context.build(options)
    vm = _one_vm(options, resolved, "start requires a VM name")
    script = resolved.scripts_dir / f"start-{vm.id}.sh"
    if script.is_file() and os.access(script, os.X_OK):
        console.say(f"starting VM '{vm.id}' via generated script...")
        _exec_path(script)
    match sys.platform:
        case "darwin":
            _start_macos(resolved.vm_dir, vm)
        case "linux":
            tools.require("virsh")
            _exec(("virsh", "start", vm.id))
        case "win32":
            _start_windows(resolved, vm)
        case other:
            console.error(f"cannot start '{vm.id}' on platform {other}")


def stop(options: Options) -> int:
    """Stop one VM, through its generated script when setup wrote one."""
    resolved = context.build(options)
    vm = _one_vm(options, resolved, "stop requires a VM name")
    script = resolved.scripts_dir / f"stop-{vm.id}.sh"
    if script.is_file() and os.access(script, os.X_OK):
        console.say(f"stopping VM '{vm.id}' via generated script...")
        _exec_path(script)
    match sys.platform:
        case "darwin":
            _stop_macos(vm)
        case "linux":
            _stop_linux(vm.id)
        case "win32":
            _stop_windows(resolved, vm.id)
        case other:
            console.error(f"cannot stop '{vm.id}' on platform {other}")
    return 0


def _one_vm(options: Options, resolved: context.Context, message: str) -> Vm:
    """Return the single VM the line names, or abandon the run."""
    if not options.arguments:
        console.error(message, show_usage=True)
    return manifest.require(resolved.vms, options.arguments[0])


def _start_macos(vm_dir: Path, vm: Vm) -> NoReturn:
    """Start a Tart guest, or a UTM guest through ``utmctl`` or its bundle."""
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
    if shutil.which("utmctl") is not None:
        _exec(("utmctl", "start", vm.id))
    bundle = vm_dir / f"{vm.id}.utm"
    if bundle.is_dir():
        _exec(("open", str(bundle)))
    console.error(
        f"cannot start '{vm.id}': no generated script, utmctl not found, "
        f"and no UTM bundle at {bundle}"
    )


def _stop_macos(vm: Vm) -> NoReturn:
    """Stop a Tart guest or a UTM guest through the command each one exposes."""
    if vm.type == "macOS":
        tools.require("tart")
        _exec(("tart", "stop", vm.id))
    tools.require("utmctl")
    _exec(("utmctl", "stop", vm.id))


def _stop_linux(vm_id: str) -> None:
    """Ask libvirt for an ACPI shutdown, and destroy only a guest that refuses."""
    tools.require("virsh")
    # WHY: the shell discarded the shutdown child's own stderr because the
    # warning below is the report; a failure is never silent.
    completed = process.run(("virsh", "shutdown", vm_id), check=False)
    if completed.ok:
        console.say(f"ACPI shutdown signal sent to '{vm_id}'")
        return
    console.warn("virsh shutdown failed; trying virsh destroy...")
    _exec(("virsh", "destroy", vm_id))


def _start_windows(resolved: context.Context, vm: Vm) -> NoReturn:
    """Start an Android guest under QEMU, or run its generated start script.

    An Android guest's QEMU argument list is Python's, so its generated script
    only delegates back here and would start a second nucleus run.
    """
    if vm.type == "Android":
        console.say(f"starting Android VM '{vm.id}' under QEMU...")
        _exec(android_qemu.arguments(vm, vm_dir=resolved.vm_dir))
    script = resolved.scripts_dir / f"start-{vm.id}.ps1"
    if script.is_file():
        _exec(("pwsh", "-File", str(script)))
    console.error(f"cannot start '{vm.id}': no start script at {script}")


def _stop_windows(resolved: context.Context, vm_id: str) -> NoReturn:
    """Run the generated PowerShell stop script, or name the path it should be at."""
    script = resolved.scripts_dir / f"stop-{vm_id}.ps1"
    if script.is_file():
        _exec(("pwsh", "-File", str(script)))
    console.error(f"cannot stop '{vm_id}': no stop script at {script}")


def _exec(argv: tuple[str, ...]) -> NoReturn:
    """Replace this process with ``argv`` resolved on ``PATH``.

    The streams are flushed first: ``exec`` replaces the process without
    unwinding Python's buffered writers, so an unflushed line would vanish.
    """
    sys.stdout.flush()
    sys.stderr.flush()
    os.execvp(argv[0], list(argv))


def _exec_path(path: Path) -> NoReturn:
    """Replace this process with the script at ``path``."""
    sys.stdout.flush()
    sys.stderr.flush()
    os.execv(str(path), [str(path)])
