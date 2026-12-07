"""``sync``: refreshing generated VM configuration.

Nothing here provisions a disk. The step renders the descriptors, rewrites the
start and stop helpers, and then registers the guests with whichever hypervisor
the host has: UTM bundles on macOS, ``virsh define`` on NixOS, and nothing on
Windows, where the refreshed scripts are the whole product.

A guest that is already running keeps its old configuration until it restarts,
so the run closes by naming every one of them.
"""

import platform
import sys
from pathlib import Path

from nucleus.core import process
from nucleus_vm import (
    console,
    context,
    descriptor,
    identity,
    manifest,
    scripts,
    tools,
    utm,
)
from nucleus_vm.options import Options

"""Public API of this module."""
__all__ = ("run",)

"""Where UTM installs itself, the guard ``vm_sync_utm_vms`` read."""
_UTM_APP = Path("/Applications/UTM.app")

"""Where UTM keeps its own command line client."""
_UTMCTL = _UTM_APP / "Contents" / "MacOS" / "utmctl"

"""Where the NixOS module writes one domain XML per guest."""
_LIBVIRT_DIR = Path("/var/lib/nucleus/vms")

"""How long ``wait_for_utm_registration`` polled before giving up, in seconds."""
_REGISTRATION_TIMEOUT = 120.0

"""Where the macOS config task writes one rendered plist per guest."""
_UTM_TEMPLATE_DIR = Path.home() / "Library" / "Application Support" / "nucleus" / "vms"


def run(options: Options) -> int:
    """Refresh the generated configuration for every manifest guest."""
    resolved = context.prepare(options, dry_run=options.dry_run)
    selected = _selected(resolved, options)
    descriptor.write_all(
        resolved.vms,
        resolved.vm_dir,
        resolved.repo_root,
        dry_run=options.dry_run,
    )
    scripts.write_all(
        selected,
        resolved.vm_dir,
        resolved.templates_dir,
        resolved.repo_root,
        dry_run=options.dry_run,
        host_kind_for=lambda vm_type: scripts.host_kind(vm_type, platform.system()),
        machine=platform.machine(),
        qemu_system=_qemu_system(),
    )
    scripts.prune(
        resolved.vm_dir / "scripts",
        scripts.desired_names(selected),
        dry_run=options.dry_run,
    )
    _sync_host(resolved, options)
    _warn_running(resolved)
    return 0


def _sync_host(resolved: context.Context, options: Options) -> None:
    """Register every guest with the hypervisor this host runs."""
    system = platform.system()
    if system == "Darwin":
        _sync_utm(resolved, options)
    elif system == "Linux":
        _sync_libvirt(resolved, options)
    else:
        console.say(
            "Windows VM sync: start/stop scripts refreshed "
            "(no hypervisor domain to define)"
        )


def _sync_utm(resolved: context.Context, options: Options) -> None:
    """Register every guest with UTM, which owns its own bundle state."""
    utm.sync_all(
        resolved,
        utm_app=_UTM_APP,
        template_dir=_UTM_TEMPLATE_DIR,
        registered=_registered_names,
        open_bundle=_open_bundle,
        deregister=_deregister,
        wait_registered=_wait_registered,
        dry_run=options.dry_run,
    )


def _sync_libvirt(resolved: context.Context, options: Options) -> None:
    """Define each guest from the domain XML the NixOS module installed."""
    if not tools.which("virsh"):
        console.say("virsh not found in PATH; libvirtd may not be enabled yet")
        console.say(
            "apply the NixOS configuration first so vms.nix activates libvirtd"
        )
        return
    _start_default_network(options)
    for vm in resolved.vms:
        domain = _LIBVIRT_DIR / f"{vm.id}-domain.xml"
        if not domain.is_file():
            console.warn(
                f"domain XML not found at {domain}; apply the NixOS config first"
            )
            continue
        if options.dry_run:
            console.dry_run(f"virsh define {domain}")
        elif _virsh("define", str(domain)):
            console.say(f"VM {vm.id!r} defined/updated in libvirt")
        else:
            console.warn(f"virsh define failed for {vm.id!r}; check libvirtd status")
    console.say("NixOS VM sync complete")


def _start_default_network(options: Options) -> None:
    """Bring the libvirt default network up once, tolerating a failed step.

    A guest with no network is still worth defining, so each failure warns and
    the run continues, which is what the shell's ``warn`` did.
    """
    if not _virsh("net-list", "--all"):
        return
    if not _virsh("net-list"):
        return
    if "default" not in _virsh_output("net-list", "--all"):
        return
    if "default" in _virsh_output("net-list"):
        active = any(
            line.split()[:1] == ["default"] and "active" in line
            for line in _virsh_output("net-list").splitlines()
        )
        if active:
            return
    console.say("starting libvirt default network...")
    if options.dry_run:
        console.dry_run("virsh net-start default")
        console.dry_run("virsh net-autostart default")
        return
    if not _virsh("net-start", "default"):
        console.warn(
            "failed to start libvirt default network; guest networking may be "
            "unavailable until it is started manually"
        )
    if not _virsh("net-autostart", "default"):
        console.warn(
            "failed to mark libvirt default network for autostart; future boots "
            "may require manual recovery"
        )


def _warn_running(resolved: context.Context) -> None:
    """Name every running guest whose configuration is now stale."""
    try:
        running = manifest.running_ids(resolved.host, platform=sys.platform)
    except console.VmError:
        return
    for vm_id in running:
        if vm_id:
            console.warn(
                f"VM {vm_id!r} is running; stop and restart it for config changes "
                "(e.g. port forwards) to take effect"
            )


def _selected(
    resolved: context.Context, options: Options
) -> tuple[manifest.Vm, ...]:
    """Return the guests a sync renders: the named ones, or every manifest entry.

    A sync renders disabled guests too, because their start and stop helpers are
    still the way to run one.
    """
    if not options.arguments:
        return identity.ordered(resolved.vms)
    wanted = set(options.arguments)
    known = {vm.id for vm in resolved.vms}
    unknown = sorted(wanted - known)
    if unknown:
        raise console.VmError(f"unknown VM(s): {', '.join(unknown)}")
    return tuple(vm for vm in resolved.vms if vm.id in wanted)


def _qemu_system() -> str:
    """Return the Scoop-installed QEMU binary the Windows helpers name."""
    arch = "aarch64" if platform.machine() in {"arm64", "aarch64"} else "x86_64"
    return f"$HOME/scoop/apps/qemu/current/qemu-system-{arch}.exe"


def _virsh(*arguments: str) -> bool:
    """Run one ``virsh`` command, reporting whether it succeeded."""
    try:
        process.run(("virsh", *arguments))
    except process.CommandFailed:
        return False
    return True


def _virsh_output(*arguments: str) -> str:
    """Return one ``virsh`` command's stdout, or an empty string when it fails."""
    try:
        return process.run(("virsh", *arguments)).stdout
    except process.CommandFailed:
        return ""


def _registered_names() -> tuple[str, ...]:
    """Return the guest names UTM currently knows about."""
    try:
        listed = process.run((str(_UTMCTL), "list")).stdout
    except process.CommandFailed:
        return ()
    names: list[str] = []
    for line in listed.splitlines()[1:]:
        fields = line.split()
        if fields:
            names.append(fields[0])
    return tuple(names)


def _open_bundle(bundle: Path) -> bool:
    """Ask UTM to adopt ``bundle``, reporting whether the request was sent."""
    try:
        process.run(("open", str(bundle)))
    except process.CommandFailed:
        return False
    return True


def _deregister(name: str) -> bool:
    """Remove a stale UTM registration, so a re-opened bundle replaces it."""
    try:
        process.run((str(_UTMCTL), "delete", name))
    except process.CommandFailed:
        return False
    return True


def _wait_registered(name: str) -> bool:
    """Poll until UTM lists ``name``, within the timeout the shell used."""
    deadline = _REGISTRATION_TIMEOUT
    while deadline > 0:
        if name in _registered_names():
            return True
        process.run(("/bin/sleep", "1"), check=False)
        deadline -= 1
    return False
