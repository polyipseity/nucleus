"""Refresh the macOS UTM bundles, their hard links, and their registration.

``vm_sync_utm`` and its helpers in ``src/scripts/lib/vm.sh`` copied the
Nix-rendered ``config.plist`` into each ``.utm`` bundle, hard-linked the
canonical disks into it, adopted the NVRAM file UTM generates, and
re-registered a bundle whose runtime state had drifted from the template. Every
side effect that leaves this module -- opening a bundle, listing or deleting a
UTM registration, waiting for one to appear -- arrives as a callable, so the
whole flow runs in a test without UTM installed.
"""

import filecmp
import os
import shutil
import stat
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from nucleus_vm import console, context, deletion, manifest
from nucleus_vm.manifest import Vm

"""Public API of this module."""
__all__ = ("sync_all", "sync_one")

"""The guest type that runs under Tart, so it never gets a UTM bundle."""
_MACOS_TYPE = "macOS"

"""The guest type whose userdata disk is linked into the bundle."""
_ANDROID_TYPE = "Android"

"""The plist UTM reads from the bundle root."""
_CONFIG = "config.plist"

"""The bundle-local directory every disk is hard-linked into."""
_BUNDLE_DATA = "Data"

"""The screenshot UTM writes to the bundle root."""
_SCREENSHOT = "screenshot.png"

"""The bundle-local Android userdata disk name, which carries a space."""
_USERDATA_DISK = "user data.qcow2"

"""The bundle-local system base disk name, which carries a space."""
_SYSTEM_BASE_DISK = "system base.qcow2"

"""The bundle-local NVRAM file name, which UTM generates on first import."""
_NVRAM = "efi_vars.fd"

"""The canonical NVRAM name, which sits in ``data/`` beside the other disks."""
_NVRAM_CANONICAL = "{id} (nvram).fd"

"""The suffix a re-registration stages the bundle under."""
_STAGING_SUFFIX = ".reimport"

"""The substrings that mark a template from before the QEMU device rename."""
_STALE_MARKERS = (
    "virtio-ramfb-gl",
    "<key>DirectorySharing</key>",
    "<key>ReadOnlySharing</key>",
    "<key>SharedDirectories</key>",
)

"""The keys ``vm_validate_utm_plist_template`` required, in the shell's order."""
_REQUIRED_KEYS = (
    "IconCustom",
    "Sound",
    "ClipboardSharing",
    "DirectoryShareReadOnly",
    "DownscalingFilter",
    "UpscalingFilter",
    "NativeResolution",
    "MacAddress",
    "IsolateFromHost",
    "PortForward",
    "AdditionalArguments",
    "BalloonDevice",
    "DebugLog",
    "PS2Controller",
    "RNGDevice",
    "RTCLocalTime",
    "TPMDevice",
    "MaximumUsbShare",
    "UsbBusSupport",
    "UsbSharing",
    "CPUFlagsAdd",
    "CPUFlagsRemove",
    "ForceMulticore",
    "JITCacheSize",
)


@dataclass(frozen=True, slots=True)
class _Link:
    """The three lines one hard-link helper writes for one disk kind."""

    planned: str
    already: str
    linked: str


"""The lines ``vm_link_android_userdata_to_utm_bundle`` wrote."""
_USERDATA_LINK = _Link(
    planned="link Android userdata into UTM bundle",
    already="Android userdata disk already linked",
    linked="linked Android userdata disk into UTM bundle",
)

"""The lines ``vm_link_system_base_to_utm_bundle`` wrote."""
_SYSTEM_BASE_LINK = _Link(
    planned="link system base into UTM bundle",
    already="system base already linked",
    linked="linked system base into UTM bundle",
)


def sync_all(
    resolved: context.Context,
    *,
    utm_app: Path,
    template_dir: Path,
    registered: Callable[[], tuple[str, ...]],
    open_bundle: Callable[[Path], bool],
    deregister: Callable[[str], bool],
    wait_registered: Callable[[str], bool],
    dry_run: bool,
) -> None:
    """Sync every enabled VM this host runs, as ``vm_sync_utm_vms`` did.

    A host without ``utm_app`` says so and returns, because a UTM bundle can
    only be refreshed where UTM is installed.
    """
    if not utm_app.is_dir():
        console.say(f"UTM not found at {utm_app}; skipping macOS VM sync")
        return
    for vm in manifest.host_enabled(resolved.vms, resolved.host):
        sync_one(
            vm,
            resolved.vm_dir / f"{vm.id}.utm",
            data_dir=resolved.data_dir,
            system_image=resolved.system_image(vm.type),
            template_dir=template_dir,
            registered=registered,
            open_bundle=open_bundle,
            deregister=deregister,
            wait_registered=wait_registered,
            dry_run=dry_run,
        )
    console.say("macOS VM sync complete")


def sync_one(
    vm: Vm,
    bundle: Path,
    *,
    data_dir: Path,
    system_image: Path,
    template_dir: Path,
    registered: Callable[[], tuple[str, ...]],
    open_bundle: Callable[[Path], bool],
    deregister: Callable[[str], bool],
    wait_registered: Callable[[str], bool],
    dry_run: bool,
) -> None:
    """Refresh one existing UTM bundle, as ``vm_sync_utm`` did.

    ``data_dir`` holds the canonical writable disks and ``system_image`` is the
    pristine base the overlay backs onto. A rejected template leaves the plist
    and the registration alone; a bundle holding no plist yet is left untouched
    entirely, because it cannot be imported.

    Raises:
        VmError: When a hard link or the plist copy cannot be made.
    """
    if vm.type == _MACOS_TYPE:
        return
    if not bundle.is_dir():
        console.notice(
            f"UTM bundle not found for '{vm.name}'; run 'nucleus-vm setup' to create it"
        )
        return
    _remove_screenshot(bundle, dry_run=dry_run)
    console.say(f"syncing UTM VM '{vm.name}'...")
    config = bundle / _CONFIG
    template = _validated_template(vm.id, template_dir)
    # WHY: the shell returned only when the bundle held no plist to keep; a
    # bundle that already holds one still gets its disk links refreshed.
    if template is None and not config.is_file():
        return
    drifted = (
        template is not None
        and config.is_file()
        and not filecmp.cmp(template, config, shallow=False)
    )
    if drifted:
        console.say(
            "detected config drift in existing bundle; VM will be re-registered "
            f"to refresh runtime state: {vm.id}"
        )
    bundle_data = bundle / _BUNDLE_DATA
    if vm.type == _ANDROID_TYPE:
        _hard_link(
            data_dir / f"{vm.id}.qcow2",
            bundle_data / _USERDATA_DISK,
            messages=_USERDATA_LINK,
            dry_run=dry_run,
        )
    _hard_link(
        system_image,
        bundle_data / _SYSTEM_BASE_DISK,
        messages=_SYSTEM_BASE_LINK,
        dry_run=dry_run,
    )
    if template is not None:
        _apply(
            vm.id,
            bundle,
            template,
            drifted=drifted,
            registered=registered,
            open_bundle=open_bundle,
            deregister=deregister,
            wait_registered=wait_registered,
            dry_run=dry_run,
        )
    _adopt_nvram(
        bundle_data / _NVRAM,
        data_dir / _NVRAM_CANONICAL.format(id=vm.id),
        dry_run=dry_run,
    )


def _remove_screenshot(bundle: Path, *, dry_run: bool) -> None:
    """Purge the screenshot UTM keeps until the next VM start, as provisioning did.

    A removal the deletion transport refuses is reported and skipped, so the
    stale image survives instead of the run ending.
    """
    screenshot = bundle / _SCREENSHOT
    if not screenshot.is_file():
        return
    if dry_run:
        console.dry_run(f"remove UTM screenshot: {screenshot}")
        return
    if not deletion.remove(screenshot):
        console.error_line(f"failed to remove stale UTM screenshot: {screenshot}")
        return
    console.say(f"removed stale UTM screenshot: {screenshot}")


def _validated_template(vm_id: str, template_dir: Path) -> Path | None:
    """Return the Nix-rendered plist, or ``None`` after naming why it is unusable.

    The two rejection reasons keep the shell's wording: a template carrying a
    pre-rename device or sharing key, and one missing any key the bundle needs.
    """
    template = template_dir / f"{vm_id}-config.plist"
    if not template.is_file():
        console.warn(
            f"UTM config template not found at {template}; apply the macOS config first"
        )
        return None
    text = template.read_text(encoding="utf-8", errors="replace")
    if any(marker in text for marker in _STALE_MARKERS):
        console.warn(
            f"stale UTM template detected at {template}; "
            "run home-manager switch (or nucleus apply) before vm sync"
        )
        return None
    missing = [key for key in _REQUIRED_KEYS if f"<key>{key}</key>" not in text]
    if missing:
        console.warn(
            f"stale or incomplete UTM template detected at {template} "
            f"(missing key(s): {' '.join(missing)}); "
            "run home-manager switch (or nucleus apply) before vm sync"
        )
        return None
    return template


def _hard_link(canonical: Path, link: Path, *, messages: _Link, dry_run: bool) -> None:
    """Hard-link ``canonical`` to ``link``, quiet when the canonical file is absent.

    Two paths on one inode are already linked and are reported, never relinked.

    Raises:
        VmError: When the filesystem refuses the link.
    """
    if not canonical.is_file():
        return
    if dry_run:
        console.dry_run(f"{messages.planned}: {link} -> {canonical}")
        return
    link.parent.mkdir(parents=True, exist_ok=True)
    if link.is_file() and _same_inode(link, canonical):
        console.say(f"{messages.already}: {link}")
        return
    _relink(canonical, link)
    console.say(f"{messages.linked}: {link}")


def _adopt_nvram(bundle_nvram: Path, canonical: Path, *, dry_run: bool) -> None:
    """Adopt UTM's generated ``efi_vars.fd`` into ``data/`` and link it back.

    UEFI variables are per-VM writable state, so they belong beside every other
    writable disk. The bytes are copied only when the two files differ; neither
    side is ever deleted.

    Raises:
        VmError: When the copy or the link back cannot be made.
    """
    if not bundle_nvram.is_file():
        return
    if dry_run:
        console.dry_run(f"adopt UTM NVRAM vars: {bundle_nvram} -> {canonical}")
        return
    if not canonical.is_file() or not filecmp.cmp(
        bundle_nvram, canonical, shallow=False
    ):
        canonical.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(bundle_nvram, canonical)
        console.say(f"adopted UTM NVRAM vars into data/: {canonical}")
    else:
        console.say(f"NVRAM vars already canonical: {canonical}")
    # WHY: the bundle file becomes the second link to the canonical copy, so the
    # canonical file holding the adopted bytes is never the path being removed.
    _relink(canonical, bundle_nvram)
    console.say(f"linked NVRAM vars into UTM bundle: {bundle_nvram}")


def _apply(
    name: str,
    bundle: Path,
    template: Path,
    *,
    drifted: bool,
    registered: Callable[[], tuple[str, ...]],
    open_bundle: Callable[[Path], bool],
    deregister: Callable[[str], bool],
    wait_registered: Callable[[str], bool],
    dry_run: bool,
) -> None:
    """Refresh the bundle plist, then open it or repair its stale registration.

    An unregistered bundle is opened for the first import. A registered bundle
    whose plist drifted is re-registered, and one that did not is left alone.
    A failure at either step warns and keeps the current registration.
    """
    config = bundle / _CONFIG
    if dry_run:
        console.dry_run(f"refresh UTM bundle {bundle} from {template}")
        return
    shutil.copyfile(template, config)
    config.chmod(config.stat().st_mode | stat.S_IWUSR)
    console.say(f"refreshed UTM bundle config: {bundle}")
    if name not in registered():
        console.say(f"opening UTM bundle in place: {bundle}")
        if not open_bundle(bundle):
            console.warn(
                f"opening {bundle} failed; ensure UTM can access the managed "
                "VM directory and retry"
            )
            return
        if wait_registered(name):
            console.say(f"UTM VM opened and registered: {name}")
            return
        console.warn(
            f"UTM did not register VM '{name}' within timeout; "
            "open UTM and retry vm sync"
        )
        return
    if not drifted:
        console.say(f"UTM VM already registered: {name}")
        return
    console.say(f"repairing stale UTM runtime registration for {name}")
    if _re_register(
        name,
        bundle,
        open_bundle=open_bundle,
        deregister=deregister,
        wait_registered=wait_registered,
    ):
        console.say(f"stale UTM registration repaired: {name}")


def _re_register(
    name: str,
    bundle: Path,
    *,
    open_bundle: Callable[[Path], bool],
    deregister: Callable[[str], bool],
    wait_registered: Callable[[str], bool],
) -> bool:
    """Re-import ``bundle`` through a staged copy, as ``re_register_utm_bundle`` did.

    The bundle is staged under ``.reimport`` first, so a failed delete or open
    leaves the managed tree intact. Every failure warns and returns ``False``,
    leaving the current registration in place.
    """
    staging = bundle.with_name(bundle.name + _STAGING_SUFFIX)
    if not _discard(staging):
        console.warn(
            f"failed to clear the staging copy {staging}; keeping current registration"
        )
        return False
    try:
        shutil.copytree(bundle, staging, symlinks=True)
    except OSError as error:
        sys.stderr.write(f"{error}\n")
        console.warn(
            f"failed to stage re-registration backup for {name}; "
            "keeping current registration"
        )
        return False
    if not deregister(name):
        console.warn(
            f"failed to delete stale UTM registration for {name}; "
            "keeping current registration"
        )
        _discard(staging)
        return False
    if not _discard(bundle):
        console.warn(
            f"failed to restore bundle after re-registration delete for {name}"
        )
        return False
    try:
        staging.rename(bundle)
    except OSError as error:
        sys.stderr.write(f"{error}\n")
        console.warn(
            f"failed to restore bundle after re-registration delete for {name}"
        )
        return False
    console.say(f"re-opening UTM bundle to refresh registration: {bundle}")
    if not open_bundle(bundle):
        console.warn(
            f"opening {bundle} failed after re-registration; open it manually in UTM"
        )
        return False
    if not wait_registered(name):
        console.warn(
            f"UTM did not re-register VM '{name}' within timeout after "
            "stale-config repair"
        )
        return False
    return True


def _relink(canonical: Path, link: Path) -> None:
    """Replace ``link`` with a hard link to ``canonical``.

    Raises:
        VmError: When the filesystem refuses the link.
    """
    # WHY: replacing the destination drops a second link to some other inode;
    # the canonical file that holds the bytes is never removed.
    link.unlink(missing_ok=True)
    try:
        os.link(canonical, link)
    except OSError as error:
        raise console.VmError(
            f"failed to link {link} -> {canonical}: {error}"
        ) from error


def _same_inode(left: Path, right: Path) -> bool:
    """Return whether both paths name one inode, as the shell's ``-ef`` did."""
    try:
        return os.path.samefile(left, right)
    except OSError:
        return False


def _discard(path: Path) -> bool:
    """Remove ``path`` through the deletion transport, reporting whether it left.

    A host with no recoverable transport reports the defect and refuses, which a
    re-registration reads as a failed step so the current registration stays.
    """
    if not path.exists():
        return True
    try:
        return deletion.remove(path, recursive=True)
    except console.VmError:
        return False
