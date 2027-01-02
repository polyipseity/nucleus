"""``setup``: making this host's disks, bundles, and domains exist.

Each hypervisor has its own setup branch, and the fitting one runs per VM. Each
branch asks the same three questions -- is the type image usable, does the data
disk exist and match its marker, does the bundle or domain reference it -- so
the answers live here once and only the hypervisor-specific tail differs.
"""

import platform
import shutil
from pathlib import Path

from nucleus.core import stream
from nucleus.core.identity import VM
from nucleus_vm import (
    console,
    context,
    disk,
    manifest,
    provision_marker,
    sizes,
    sync,
    utm,
)
from nucleus_vm.options import Options

"""Public API of this module."""
__all__ = ("setup",)

"""The label every VM child line carries."""
_LABEL = VM.name

"""Where the applied macOS config renders each guest's ``config.plist``."""
_UTM_TEMPLATE_DIR = sync._UTM_TEMPLATE_DIR

"""The platform name ``platform.system`` reports, read once per process."""
_SYSTEM = platform.system()

"""The guest type Tart runs instead of a UTM bundle."""
_MACOS_TYPE = "macOS"

"""The guest type whose userdata disk is created empty."""
_ANDROID_TYPE = "Android"


def setup(options: Options) -> int:
    """Provision every VM this host runs, or only the ones named."""
    resolved = context.build(options)
    targets = _selected(resolved, options)
    setupter = (
        _setup_macos
        if _SYSTEM == "Darwin"
        else _setup_linux
        if _SYSTEM == "Linux"
        else _setup_windows
    )
    for vm in targets:
        setupter(resolved, options, vm)
    if _SYSTEM != "Darwin":
        sync.run(options)
    console.done()
    return 0


def _selected(resolved: context.Context, options: Options) -> tuple[manifest.Vm, ...]:
    """Return the VMs to provision: the named ones, else every enabled one."""
    if not options.arguments:
        return manifest.host_enabled(resolved.vms, resolved.host)
    known = {vm.id: vm for vm in resolved.vms}
    selected: list[manifest.Vm] = []
    for vm_id in options.arguments:
        vm = known.get(vm_id)
        if vm is None:
            console.error(f"VM {vm_id!r} not found in manifest")
        selected.append(vm)
    return tuple(selected)


def _usable_image(vm: manifest.Vm, resolved: context.Context) -> Path | None:
    """Return the type image when it exists and validates, else ``None``.

    A missing or undersized image is a warning, not a failure: the build may
    still be running, and the caller skips this guest only.
    """
    image = resolved.system_image(vm.type)
    if not image.is_file():
        console.warn(f"image not found: {image}, build failed or type not supported")
        return None
    if not disk.validate(
        image, f"pre-built image for {vm.id}", sizes.parse_size(vm.min_image_size)
    ):
        console.warn(f"pre-built image is invalid for {vm.id!r}: {image}")
        return None
    return image


def _ensure_disk(vm: manifest.Vm, resolved: context.Context, options: Options) -> bool:
    """Create the data disk when absent, then report drift without touching it."""
    target = resolved.disk(vm.id)
    if not target.is_file():
        base = resolved.system_image(vm.type)
        if options.dry_run:
            console.dry_run(f"ensure data disk: {target}, overlay on {base}")
            return True
        target.parent.mkdir(parents=True, exist_ok=True)
        disk.create(target, base)
        console.say(f"data disk ready: {target}")
        return True
    console.say(f"data disk already exists: {target}")
    _report_drift(vm, resolved)
    return True


def _report_drift(vm: manifest.Vm, resolved: context.Context) -> None:
    """Say whether the disk still matches its inputs; never repair here."""
    credentials = resolved.credentials
    if credentials is None:
        return
    marker = provision_marker.marker_for(resolved.disk(vm.id))
    expected = provision_marker.fingerprint(vm, resolved.vms_dir, credentials)
    if provision_marker.matches(marker, expected):
        return
    if vm.type == _ANDROID_TYPE:
        provision_marker.refresh(marker, expected)
        return
    console.say(
        f"guest provision drift detected for {vm.id!r}, run "
        f"'nucleus vm inject {vm.id}' to re-inject in place, data disk preserved"
    )


def _setup_macos(resolved: context.Context, options: Options, vm: manifest.Vm) -> None:
    """Provision one macOS guest: Tart for macOS, a UTM bundle otherwise."""
    if vm.type == _MACOS_TYPE:
        names = _tart_names()
        if vm.id not in names:
            console.warn(
                f"tart VM {vm.id!r} not found, Packer build may have failed "
                "or was skipped"
            )
            return
        if options.dry_run:
            console.dry_run(f"verify tart VM registration: {vm.id}")
        else:
            console.say(f"tart VM ready: {vm.id}, start with tart run {vm.id}")
        return
    _setup_utm(resolved, options, vm)


def _setup_utm(resolved: context.Context, options: Options, vm: manifest.Vm) -> None:
    """Configure one UTM bundle, linking the canonical disks into it."""
    if vm.type == _MACOS_TYPE:
        console.say(
            f"macOS guest {vm.id!r} stays on Tart runtime, skipping UTM bundle "
            "provisioning for this VM"
        )
        return
    bundle = resolved.vm_dir / f"{vm.id}.utm"
    if bundle.is_dir():
        console.say(f"UTM bundle already exists: {bundle}, refreshing config.plist")
    if not options.dry_run and _usable_image(vm, resolved) is None:
        return
    if options.dry_run:
        console.dry_run(f"provision UTM bundle disks for {bundle}")
    else:
        (bundle / "Data").mkdir(parents=True, exist_ok=True)
        if vm.type != _ANDROID_TYPE:
            _ensure_disk(vm, resolved, options)
    utm.sync_one(
        vm,
        bundle,
        data_dir=resolved.data_dir,
        system_image=resolved.system_image(vm.type),
        template_dir=_UTM_TEMPLATE_DIR,
        registered=sync._registered_names,
        open_bundle=sync._open_bundle,
        deregister=sync._deregister,
        wait_registered=sync._wait_registered,
        dry_run=options.dry_run,
    )


def _setup_linux(resolved: context.Context, options: Options, vm: manifest.Vm) -> None:
    """Provision one libvirt guest's disks, then leave the domain to ``sync``."""
    console.say(f"configuring libvirt VM {vm.name!r}, hosts {', '.join(vm.hosts)}")
    if (
        vm.type != _ANDROID_TYPE
        and not options.dry_run
        and _usable_image(vm, resolved) is None
    ):
        return
    if not options.dry_run and vm.type != _ANDROID_TYPE:
        _ensure_disk(vm, resolved, options)


def _setup_windows(
    resolved: context.Context, options: Options, vm: manifest.Vm
) -> None:
    """Provision one Windows host's QEMU disks."""
    console.say(f"configuring Windows QEMU VM {vm.name!r}, hosts {', '.join(vm.hosts)}")
    if vm.type == _ANDROID_TYPE:
        _ensure_android_userdata(resolved, options, vm)
        return
    if not options.dry_run:
        if _usable_image(vm, resolved) is None:
            return
        _ensure_disk(vm, resolved, options)


def _ensure_android_userdata(
    resolved: context.Context, options: Options, vm: manifest.Vm
) -> None:
    """Create or grow the Android userdata disk, which is never injected."""
    target = resolved.disk(vm.id)
    wanted = sizes.parse_size(vm.disk_size)
    if options.dry_run:
        console.dry_run(f"ensure Android userdata disk: {target}, {wanted} bytes")
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    if not target.is_file():
        console.say(f"creating Android userdata disk for {vm.id!r}, {wanted} bytes")
        stream.run(
            ["qemu-img", "create", "-f", "qcow2", str(target), str(wanted)],
            display=stream.Display.LIVE,
            label=_LABEL,
            check=True,
        )
        return
    console.say(f"Android userdata disk already exists: {target}")
    current = disk.virtual_size(target)
    if current < wanted:
        console.say(
            f"growing Android userdata disk for {vm.id!r} from {current} to "
            f"{wanted} bytes, grow-only"
        )
        disk.resize(target, wanted, shrink=False)


def _tart_names() -> tuple[str, ...]:
    """Return the guests Tart has registered, or none when Tart is unavailable."""
    if shutil.which("tart") is None:
        return ()
    completed = stream.run(
        ["tart", "list"],
        display=stream.Display.HIDDEN,
        reason=stream.HiddenReason.PROTOCOL,
        label=_LABEL,
        check=False,
    )
    if not completed.ok:
        return ()
    lines = completed.stdout.splitlines()[1:]
    return tuple(parts[1] for line in lines if len(parts := line.split()) > 1)
