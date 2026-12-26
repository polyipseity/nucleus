"""``android-config``: the Android post-provision passes.

MindTheGapps sideload, ADB key install, Magisk patch and flash, rooted
debugging, and the fake Wi-Fi switches. Every guest interaction goes through
:mod:`nucleus_vm.android`, and every host command goes through
:func:`_execute`, so a test needs no ADB, fastboot, curl, or unzip. Fake Wi-Fi
setup and revert are host-side orchestration over fixed guest shell commands.
"""

import hashlib
import shlex
import shutil
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from types import MappingProxyType
from typing import NoReturn, TextIO, cast

from nucleus.core import jsonio, stream
from nucleus.core.process import Completed
from nucleus_vm import android, console, context, files, identity, tools
from nucleus_vm.options import Options

"""Public API of this module."""
__all__ = ("check_flag", "run")

"""The post-provision manual printed when no flag is given."""
MANUAL = """Android post-provision (jqssun LineageOS 23 user build)

Flags: --gapps --adb-keys --magisk --root --fake-wifi --fake-wifi-revert

--magisk installs Magisk su. --root enables Developer options and
persist.sys.root_access (ro.debuggable stays 0; Magisk su for automation). --fake-wifi needs Magisk su.

Recovery (GApps, optional ADB keys):
  1. nucleus vm reset Android; start VM; boot LineageOS Recovery (factory-reset if needed).
  2. Recovery → Advanced → Enter fastboot.
  3. nucleus vm android-config Android --gapps
  4. Recovery → Advanced → Enable ADB.
  5. Tap Install anyway when sideload asks about signature verification.
  6. Reboot system now.
  7. Optional: nucleus vm android-config Android --adb-keys (skip if you will tap Allow on first boot).

Booted system:
  8. Finish setup wizard; enable USB debugging; tap Allow.
  9. nucleus vm android-config Android --magisk
 10. Open Magisk app; complete environment-fix if prompted; re-run --magisk if needed.
 11. nucleus vm android-config Android --root
 12. nucleus vm android-config Android --fake-wifi
"""

"""The flag block printed after the usage line."""
USAGE = """  --gapps               Sideload MindTheGapps in recovery (requires userdebug recovery).
  --adb-keys            Install host ~/.android/adbkey.pub (recovery or booted system).
  --magisk              Install Magisk on booted Lineage (user build).
  --root                Enable rooted debugging on booted Lineage (requires --magisk).
  --fake-wifi           Create wlan0 via virt_wifi on eth0 (requires Magisk su).
  --fake-wifi-revert    Remove persisted fake Wi-Fi and restore eth0.
  -h|--help             Show usage.
"""

"""Every accepted flag with the step it runs, in execution order."""
STEPS: tuple[tuple[str, str], ...] = (
    ("--gapps", "gapps"),
    ("--adb-keys", "adb-keys"),
    ("--magisk", "magisk"),
    ("--root", "root"),
    ("--fake-wifi", "fake-wifi"),
    ("--fake-wifi-revert", "fake-wifi-revert"),
)

"""The flags that print help instead of running a step."""
_HELP_FLAGS = ("-h", "--help")

"""Near-miss flags with their registered replacement hint."""
_FLAG_HINTS: Mapping[str, str] = MappingProxyType({"--adb-debug": "--adb-keys"})

"""The host tools every flag needs, in check order."""
_REQUIRED = ("adb", "curl", "fastboot", "unzip")

"""The cached GApps archive stem and extension, keyed by its URL."""
_GAPPS_CACHE = ("GApps", "zip")
"""The cached Magisk APK stem and extension, keyed by its URL."""
_MAGISK_CACHE = ("Magisk", "apk")
"""Patched boot."""
_PATCHED_BOOT = "boot Magisk patched.img"
"""Patch kit."""
_PATCH_KIT = "Magisk patch kit"

"""Where the jqssun project publishes the Linux QEMU assets."""
_JQSSUN = "https://github.com/jqssun/android-lineage-qemu/releases/latest/download"

"""The APK library directory Magisk's boot patch needs, per guest architecture."""
_MAGISK_LIB: Mapping[str, str] = {
    "aarch64": "arm64-v8a",
    "x86_64": "x86_64",
}

"""The Magisk APK members the boot patch kit is extracted from."""
_PATCH_MEMBERS = (
    "assets/boot_patch.sh",
    "assets/util_functions.sh",
    "assets/stub.apk",
    "libmagisk.so",
    "libmagiskboot.so",
    "libmagiskinit.so",
    "libinit-ld.so",
)

"""Where the patch kit is staged inside the guest."""
_PATCH_REMOTE = "/data/local/tmp/nucleus-magisk-patch"

"""Where the stock boot image is pushed inside the guest."""
_STOCK_BOOT_REMOTE = "/data/local/tmp/nucleus-stock-boot.img"

"""The staging path a booted user build installs the host ADB key from."""
_ADB_KEY_REMOTE = "/sdcard/nucleus-adbkey.pub"

"""The Magisk boot script that keeps the root properties after a reboot."""
_ROOT_PROPS_SERVICE = "/data/adb/service.d/nucleus-root-props.sh"

"""The Magisk boot script that re-creates the fake Wi-Fi link after a reboot."""
_FAKE_WIFI_SERVICE = "/data/adb/service.d/nucleus-fake-wifi.sh"

"""The package directory holding fixed guest shell payloads."""
_PAYLOADS = Path(__file__).resolve().parent / "Android" / "payloads"

"""The system shell interpreter line every guest payload starts with."""
_GUEST_SHEBANG = "#!/system/bin/sh\n"

"""The root-access value a rooted user build keeps."""
_ROOT_ACCESS = "3"

"""The deadlines, in seconds, passed to guest waits."""
_AUTHORIZED_TIMEOUT = 600.0
"""Recovery timeout."""
_RECOVERY_TIMEOUT = 300.0
"""Boot completed timeout."""
_BOOT_COMPLETED_TIMEOUT = 600.0
"""Flash boot completed timeout."""
_FLASH_BOOT_COMPLETED_TIMEOUT = 900.0
"""Fastboot timeout."""
_FASTBOOT_TIMEOUT = 180.0
"""Sideload probe timeout."""
_SIDELOAD_PROBE_TIMEOUT = 15.0
"""Sideload timeout."""
_SIDELOAD_TIMEOUT = 120.0
"""Adb recover timeout."""
_ADB_RECOVER_TIMEOUT = 30.0
"""Virt wifi timeout."""
_VIRT_WIFI_TIMEOUT = 60.0
"""Su timeout."""
_SU_TIMEOUT = 120.0

"""The short deadlines used by guest probes and async kickoffs."""
_PROBE_TIMEOUT = 3.0
"""Kickoff timeout."""
_KICKOFF_TIMEOUT = 5.0
"""How long to wait for a guest link change and for a settings write."""
_GRACE_SECONDS = 3.0
"""Settle seconds."""
_SETTLE_SECONDS = 2.0
"""Retry seconds."""
_RETRY_SECONDS = 10.0
"""Hint seconds."""
_HINT_SECONDS = 15.0
"""Su poll seconds."""
_SU_POLL_SECONDS = 5.0

"""How many times a root command and an APK install were retried."""
_ROOT_ATTEMPTS = 3
"""Install attempts."""
_INSTALL_ATTEMPTS = 12

"""The guest state the waits report as healthy."""
_DEVICE = "device"


def check_flag(flag: str) -> None:
    """Accept one workflow flag or refuse it with usage and the reason.

    Raises:
        VmError: When the flag is not accepted.
    """
    if flag in _HELP_FLAGS or any(known == flag for known, _ in STEPS):
        return
    hint = _FLAG_HINTS.get(flag)
    if hint is not None:
        _refuse(f"unknown flag: {flag} (did you mean {hint}?)")
    _refuse(f"unsupported flag: {flag}")


def run(options: Options) -> int:
    """Run every requested Android post-provision step for the one named guest."""
    vm = android._single_android(options, "android-config")
    steps = _steps(options.arguments[1:])
    if steps is None:
        return 0
    if not steps:
        sys.stdout.write(MANUAL)
        return 0
    _require_tools()
    resolved = context.build(options)
    guest = android.as_android(vm)
    for step in steps:
        if step == "gapps":
            _gapps(resolved, guest)
        elif step == "adb-keys":
            _adb_keys(guest)
        elif step == "magisk":
            _magisk(resolved, guest)
        elif step == "root":
            _root(guest)
        elif step == "fake-wifi":
            _fake_wifi(guest)
        else:
            _fake_wifi_revert(guest)
    console.say(f"android-config complete for {vm.id!r}")
    return 0


def _steps(arguments: Sequence[str]) -> list[str] | None:
    """Return the steps the flags request, or ``None`` once help was printed.

    An empty list means no flag was given, so printing the manual is the whole
    action. ``--help`` returns immediately without running a step.
    """
    requested: set[str] = set()
    for flag in arguments:
        if flag in _HELP_FLAGS:
            _usage(sys.stdout)
            return None
        check_flag(flag)
        requested.update(step for known, step in STEPS if known == flag)
    return [step for _, step in STEPS if step in requested]


def _usage(stream: TextIO) -> None:
    """Write the usage text to ``stream``; a caller mistake repeats it on stderr."""
    stream.write(
        f"usage: nucleus vm android-config <vm-name> <vm-index> [options]\n{USAGE}"
    )


def _refuse(message: str) -> NoReturn:
    """Report a caller mistake with the usage text and abandon the run.

    Raises:
        VmError: With the line already written.
    """
    console.error_line(message)
    _usage(sys.stderr)
    raise console.VmError(message, reported=True)


def _require_tools() -> None:
    """Abandon the run when a tool every flag needs is missing."""
    for name in _REQUIRED:
        tools.require(name)


def _execute(argv: Sequence[str], *, timeout: float | None = None) -> Completed:
    """Run one host command and return its captured result.

    A command that outlives its deadline reports a failure rather than raising,
    so a caller sees the timeout as exit 124 instead of an exception.
    """
    try:
        return stream.run(
            tuple(argv),
            display=stream.Display.LIVE,
            label="vm",
            timeout=timeout,
            check=False,
        )
    except TimeoutError:
        return Completed(tuple(argv), returncode=124, stdout="", stderr="timed out")


def _state(guest: android.Android) -> str:
    """Return the ADB state of the guest, refreshing the connection first.

    The stale entry is dropped and the transport reconnected before listing,
    because a network ADB entry keeps answering after the guest moves on.
    """
    serial = android.adb_serial(guest.vm)
    _execute(("adb", "disconnect", serial), timeout=_PROBE_TIMEOUT)
    _execute(("adb", "connect", serial), timeout=_PROBE_TIMEOUT)
    listed = _execute(("adb", "devices"), timeout=_PROBE_TIMEOUT).stdout
    for line in listed.splitlines():
        fields = line.split()
        if len(fields) >= 2 and fields[0] == serial:
            return fields[1]
    state = _execute(("adb", "-s", serial, "get-state"), timeout=_PROBE_TIMEOUT)
    return state.stdout.strip() or "offline"


def _reconnect(guest: android.Android) -> None:
    """Drop and reopen the ADB transport, which a guest link change needs."""
    serial = android.adb_serial(guest.vm)
    _execute(("adb", "disconnect", serial), timeout=_KICKOFF_TIMEOUT)
    _execute(("adb", "reconnect"), timeout=_KICKOFF_TIMEOUT)
    _execute(("adb", "connect", serial), timeout=_PROBE_TIMEOUT * 3)


def _su(guest: android.Android, command: str) -> tuple[int, str]:
    """Run one guest command as root, quoting it for the guest shell."""
    return android.shell(guest.vm, f"su -c {shlex.quote(command)}")


def _probe(guest: android.Android, command: str) -> tuple[int, str]:
    """Run one guest command and return its status and output."""
    return android.shell(guest.vm, command)


def _su_probe(guest: android.Android) -> bool:
    """Return whether a root shell answers ``id -u`` with uid 0."""
    status, output = _probe(guest, "su -c id -u")
    return status == 0 and output.replace("\r", "").strip() == "0"


def _shell_probe(guest: android.Android) -> bool:
    """Return whether a plain guest shell answers at all."""
    status, output = _probe(guest, "echo 1")
    return status == 0 and output.replace("\r", "").strip() == "1"


def _require_su(guest: android.Android) -> None:
    """Refuse a step that needs Magisk su, naming what the guest is missing."""
    serial = android.adb_serial(guest.vm)
    if _su_probe(guest):
        return
    if _shell_probe(guest):
        raise console.VmError(
            f"Magisk su is not available on {serial} (adb shell works); open the "
            "Magisk app and retry"
        )
    raise console.VmError(
        f"ADB is not reachable on {serial}; run adb disconnect && adb connect "
        "manually, then retry"
    )


def _has_magisk_su(guest: android.Android) -> bool:
    """Return whether the booted guest answers a root shell through Magisk su."""
    return _state(guest) == _DEVICE and _su_probe(guest)


def _su_getprop(guest: android.Android, name: str) -> str:
    """Return one guest property read through Magisk su."""
    status, output = _su(guest, f"getprop {name}")
    return output.replace("\r", "").replace("\n", "") if status == 0 else ""


def _run_root(guest: android.Android, command: str) -> bool:
    """Run a root command, reconnecting across a dropped guest link.

    The command is quoted for the guest shell, so a compound command stays one
    ``su`` argument.
    """
    for _ in range(_ROOT_ATTEMPTS):
        if _su(guest, command)[0] == 0:
            return True
        _reconnect(guest)
    return False


def _wait_root(guest: android.Android, *, timeout: float) -> bool:
    """Wait for a root shell to answer again after a guest link change."""
    serial = android.adb_serial(guest.vm)
    console.say(f"waiting for ADB on {serial} to recover (timeout {timeout:g}s)...")
    guest.poll(_GRACE_SECONDS)
    elapsed = _GRACE_SECONDS
    while elapsed < timeout:
        _reconnect(guest)
        if _su_probe(guest):
            return True
        guest.poll(1)
        elapsed += 1
    return False


def _su_link(guest: android.Android, interface: str) -> bool:
    """Return whether the guest reports ``interface`` through Magisk su."""
    status, output = _su(guest, f"ip link show {interface}")
    return status == 0 and interface in output


def _async_guest_command(body: str) -> str:
    """Return a guest shell command that runs ``body`` in the background after a delay.

    WHY the delay and redirect: renaming the ethernet interface drops the ADB
    transport the live command arrived on, so the command returns at once and
    the caller reconnects while the guest applies the change.
    """
    return f"(\n  sleep 1\n{body}) >/dev/null 2>&1 &"


def _diagnostics(guest: android.Android) -> None:
    """Report what the guest kernel and module tree hold, then continue."""
    serial = android.adb_serial(guest.vm)
    console.say(f"fake Wi-Fi diagnostics for {serial}:")
    command = (
        "uname -r; getprop ro.boot.wifi_impl; ls -la /lib/modules "
        "/vendor/lib/modules /vendor_dlkm/lib/modules 2>&1; find /vendor /odm "
        "/vendor_dlkm -name 'virt_wifi*.ko' 2>/dev/null; zcat /proc/config.gz "
        "2>/dev/null | grep -E 'CONFIG_VIRT_WIFI|CONFIG_CFG80211' || :; ip link show"
    )
    if not _run_root(guest, command):
        console.warn(
            "could not collect fake Wi-Fi diagnostics (is Magisk su available?)"
        )


def _url(guest: android.Android, field: str) -> str:
    """Return ``Android.<field>`` from the manifest, refusing an unset field."""
    block = guest.vm.document.get("Android")
    if not isinstance(block, Mapping):
        raise console.VmError(f"Android.{field} is not set in the manifest")
    # WHY: the runtime check above proves the mapping, but the document type
    # leaves the key and value types open.
    narrowed = cast("Mapping[str, jsonio.JSON]", block)
    value = narrowed.get(field)
    if not isinstance(value, str) or not value:
        raise console.VmError(f"Android.{field} is not set in the manifest")
    return value


def _src(resolved: context.Context, name: str) -> Path:
    """Return the cached artifact path ``<src>/Android/<name>``."""
    return resolved.src_dir / "Android" / name


def _cache_name(stem: str, suffix: str, url: str) -> str:
    """Return the cached artifact name for ``url`` with ``stem`` and ``suffix``."""
    digest = hashlib.sha256(url.encode("utf-8")).hexdigest()[:16]
    return f"{stem}-{digest}.{suffix}"


def _require_ok(result: Completed, *, failure: str) -> None:
    """Raise a VM error naming the failed operation when ``result`` failed.

    Raises:
        VmError: When the host command did not exit zero.
    """
    if not result.ok:
        raise console.VmError(failure)


def _guest_payload(name: str) -> str:
    """Return the full text of fixed guest payload ``name``.

    Raises:
        VmError: When the payload file cannot be read.
    """
    path = _PAYLOADS / name
    try:
        return path.read_text(encoding="utf-8")
    except OSError as error:
        raise console.VmError(
            f"failed to read guest payload {path}: {error}"
        ) from error


def _guest_body(script: str, *, payload: str) -> str:
    """Return payload ``payload`` after its required system shell shebang.

    Raises:
        VmError: When the payload does not start with the shebang.
    """
    if not script.startswith(_GUEST_SHEBANG):
        raise console.VmError(
            f"guest payload {payload} must start with {_GUEST_SHEBANG!r}"
        )
    return script.removeprefix(_GUEST_SHEBANG)


def _fetch(url: str, dest: Path, *, described: str) -> Path:
    """Download ``url`` to ``dest`` unless the artifact is already cached."""
    if dest.is_file():
        console.say(f"using cached {described}: {dest}")
        return dest
    console.say(f"downloading {described}...")
    dest.parent.mkdir(parents=True, exist_ok=True)
    if not _execute(("curl", "-fL", "-o", str(dest), url)).ok:
        raise console.VmError(f"failed to download {described} from {url}")
    return dest


def _wait_sideload(guest: android.Android, *, timeout: float) -> bool:
    """Return whether the guest reached sideload mode before ``timeout``."""
    serial = android.adb_serial(guest.vm)
    console.say(f"waiting for sideload ADB on {serial} (timeout {timeout:g}s)...")
    elapsed = 0.0
    hinted = -_HINT_SECONDS
    while elapsed < timeout:
        state = _state(guest)
        if state == "sideload":
            return True
        if elapsed >= hinted + _HINT_SECONDS:
            if state == "recovery":
                console.say(
                    "manual step: in recovery, select Apply update from ADB to enter "
                    "sideload mode"
                )
                hinted = elapsed
            elif state == "unauthorized":
                console.say(
                    "ADB unauthorized — enable ADB in recovery (Advanced → Enable ADB)"
                )
                hinted = elapsed
        step = min(guest.tick(), timeout - elapsed)
        guest.poll(step)
        elapsed += step
    return False


def _wait_virt_wifi(guest: android.Android, *, timeout: float) -> bool:
    """Wait until ADB answers and ``wlan0`` exists after the VirtWifi join."""
    serial = android.adb_serial(guest.vm)
    console.say(
        f"waiting for guest VirtWifi setup on {serial} (ADB reconnects after join; "
        f"timeout {timeout:g}s)..."
    )
    guest.poll(_GRACE_SECONDS)
    elapsed = _GRACE_SECONDS
    while elapsed < timeout:
        _reconnect(guest)
        if _su_probe(guest) and _su_link(guest, "wlan0"):
            return True
        guest.poll(1)
        elapsed += 1
    return False


def _gapps(resolved: context.Context, guest: android.Android) -> None:
    """Sideload MindTheGapps from ``Android.gappsUrl`` in recovery."""
    serial = android.adb_serial(guest.vm)
    url = _url(guest, "gappsUrl")
    if _state(guest) == _DEVICE:
        raise console.VmError(
            "MindTheGapps requires LineageOS Recovery; guest is booted to system "
            "(device)"
        )
    android.wait_recovery(guest, timeout=_RECOVERY_TIMEOUT)
    if _wait_sideload(guest, timeout=_SIDELOAD_PROBE_TIMEOUT):
        console.say(f"guest already in sideload mode on {serial}")
    else:
        if _state(guest) == "recovery":
            console.say(f"entering sideload mode on {serial}...")
            _execute(("adb", "-s", serial, "reboot", "sideload"))
        if not _wait_sideload(guest, timeout=_SIDELOAD_TIMEOUT):
            raise console.VmError(
                "guest did not enter sideload mode; from recovery select Apply update "
                "from ADB"
            )
    archive = _fetch(
        url,
        _src(resolved, _cache_name(*_GAPPS_CACHE, url)),
        described="MindTheGapps",
    )
    console.say(
        "tap Install anyway on the VM if sideload asks about signature verification"
    )
    console.say(f"sideloading MindTheGapps to {serial}...")
    if not _execute(("adb", "-s", serial, "sideload", str(archive))).ok:
        raise console.VmError(
            "adb sideload failed; tap Install anyway on the VM if prompted, then retry"
        )
    console.say("MindTheGapps sideload finished")
    console.say("next: reboot system; then --magisk, --root, --fake-wifi")


def _adb_keys(guest: android.Android) -> None:
    """Install the host ADB public key into the guest."""
    serial = android.adb_serial(guest.vm)
    pubkey = Path.home() / ".android" / "adbkey.pub"
    if not pubkey.is_file():
        raise console.VmError(
            f"host ADB public key not found: {pubkey} (run adb once to generate keys)"
        )
    _wait_key_state(guest)
    state = _state(guest)
    if state in ("recovery", "sideload"):
        if not android.is_root(guest.vm):
            raise console.VmError(
                "recovery adb-keys requires root shell (Advanced → Enable ADB)"
            )
        _install_adb_key(serial, pubkey)
    elif state == _DEVICE:
        if not _has_magisk_su(guest):
            raise console.VmError(
                "booted adb-keys requires Magisk su (run --magisk first) or recovery "
                "--adb-keys before first boot"
            )
        _install_adb_key_su(guest, serial, pubkey)
    else:
        raise console.VmError(
            f"guest must be in recovery or booted system for adb-keys; current state: "
            f"{state}"
        )
    console.say(f"installed host ADB key on {serial} ({state})")
    if state in ("recovery", "sideload"):
        console.say("next: reboot system, then --magisk, --root, --fake-wifi")


def _wait_key_state(guest: android.Android) -> None:
    """Wait for a guest state the key install can work from."""
    state = _state(guest)
    if state in ("recovery", "sideload"):
        android.wait_recovery(guest, timeout=_RECOVERY_TIMEOUT)
    elif state == _DEVICE:
        android.wait_authorized(guest, timeout=_AUTHORIZED_TIMEOUT)
    elif state == "unauthorized":
        raise console.VmError(
            "ADB unauthorized; enable ADB in recovery (Advanced → Enable ADB) or tap "
            "Allow on booted Lineage"
        )
    else:
        raise console.VmError(f"ADB not reachable for key install (state: {state})")


def _install_adb_key(serial: str, pubkey: Path) -> None:
    """Push the key over the recovery shell with its owner, mode, and label."""
    _require_ok(
        _execute(("adb", "-s", serial, "push", str(pubkey), "/data/misc/adb/adb_keys")),
        failure=f"failed to push host ADB key to {serial}",
    )
    _require_ok(
        _execute(
            (
                "adb",
                "-s",
                serial,
                "shell",
                (
                    "chmod 640 /data/misc/adb/adb_keys && chown system:shell "
                    "/data/misc/adb/adb_keys"
                ),
            )
        ),
        failure=f"failed to set host ADB key ownership on {serial}",
    )
    _require_ok(
        _execute(
            (
                "adb",
                "-s",
                serial,
                "shell",
                (
                    "(restorecon /data/misc/adb/adb_keys 2>/dev/null || chcon "
                    "u:object_r:adb_keys_file:s0 /data/misc/adb/adb_keys)"
                ),
            )
        ),
        failure=f"failed to label host ADB key on {serial}",
    )
    _require_ok(
        _execute(("adb", "-s", serial, "shell", "setprop ctl.restart adbd")),
        failure=f"failed to restart adbd on {serial}",
    )


def _install_adb_key_su(guest: android.Android, serial: str, pubkey: Path) -> None:
    """Install the key on a booted user build from a staging path."""
    _require_ok(
        _execute(("adb", "-s", serial, "push", str(pubkey), _ADB_KEY_REMOTE)),
        failure=f"failed to push host ADB key to {serial}",
    )
    command = (
        "mkdir -p /data/misc/adb && "
        f"cp {_ADB_KEY_REMOTE} /data/misc/adb/adb_keys && "
        "chmod 640 /data/misc/adb/adb_keys && "
        "chown system:shell /data/misc/adb/adb_keys && "
        "(restorecon /data/misc/adb/adb_keys 2>/dev/null || "
        "chcon u:object_r:adb_keys_file:s0 /data/misc/adb/adb_keys) && "
        f"rm -f {_ADB_KEY_REMOTE} && setprop ctl.restart adbd"
    )
    if not _run_root(guest, command):
        raise console.VmError("failed to install the host ADB key through Magisk su")


def _boot_image(resolved: context.Context, guest: android.Android) -> Path:
    """Return the cached stock boot image for the guest's architecture."""
    arch = identity.derive_arch(guest.vm.type)
    asset = f"boot_{identity.arch_suffix(guest.vm)}.img"
    return _fetch(
        f"{_JQSSUN}/{asset}",
        _src(resolved, f"boot-{arch}.img"),
        described="boot image",
    )


def _magisk_apk(resolved: context.Context, guest: android.Android) -> Path:
    """Return the cached Magisk APK, downloading it from ``Android.magiskUrl``."""
    url = _url(guest, "magiskUrl")
    return _fetch(
        url,
        _src(resolved, _cache_name(*_MAGISK_CACHE, url)),
        described="Magisk APK",
    )


def _magisk_lib(guest: android.Android) -> str:
    """Return the APK library directory the boot patch needs for this guest."""
    arch = identity.derive_arch(guest.vm.type)
    library = _MAGISK_LIB.get(arch)
    if library is None:
        raise console.VmError(f"unsupported guest architecture for Magisk: {arch}")
    return library


def _stage_patch_kit(guest: android.Android, apk: Path, out: Path) -> None:
    """Extract the boot patch kit from the Magisk APK and rename its members."""
    library = _magisk_lib(guest)
    if out.is_dir():
        shutil.rmtree(out)
    out.mkdir(parents=True)
    members = tuple(
        member if not member.startswith("lib") else f"lib/{library}/{member}"
        for member in _PATCH_MEMBERS
    )
    argv = ("unzip", "-qo", str(apk), *members, "-d", str(out))
    if not _execute(argv).ok:
        raise console.VmError(
            f"failed to extract Magisk patch kit from {apk} (lib/{library})"
        )
    for source, target in (
        ("assets/boot_patch.sh", "boot_patch.sh"),
        ("assets/util_functions.sh", "util_functions.sh"),
        ("assets/stub.apk", "stub.apk"),
    ):
        found = out / source
        if not found.is_file():
            raise console.VmError(f"Magisk APK is missing {source} ({apk})")
        found.rename(out / target)
    if (out / "assets").is_dir():
        (out / "assets").rmdir()
    for source, target in (
        ("libmagisk.so", "magisk"),
        ("libmagiskboot.so", "magiskboot"),
        ("libmagiskinit.so", "magiskinit"),
        ("libinit-ld.so", "init-ld"),
    ):
        found = out / "lib" / library / source
        if not found.is_file():
            raise console.VmError(f"Magisk APK is missing lib/{library}/{source}")
        shutil.copyfile(found, out / target)
        (out / target).chmod(0o755)
    shutil.rmtree(out / "lib")
    (out / "boot_patch.sh").chmod(0o755)
    (out / "stub.apk").chmod(0o644)


def _patch_boot(
    resolved: context.Context, guest: android.Android, boot: Path, out: Path, apk: Path
) -> None:
    """Patch the stock boot image with Magisk inside the guest."""
    serial = android.adb_serial(guest.vm)
    stage = _src(resolved, _PATCH_KIT)
    _stage_patch_kit(guest, apk, stage)
    console.say(f"patching boot image with Magisk on guest {serial}...")
    cleanup = f"rm -rf {_PATCH_REMOTE} {_STOCK_BOOT_REMOTE}"
    _execute(("adb", "-s", serial, "shell", cleanup))
    _execute(("adb", "-s", serial, "push", f"{stage}/.", f"{_PATCH_REMOTE}/"))
    _execute(("adb", "-s", serial, "push", str(boot), _STOCK_BOOT_REMOTE))
    names = " ".join(
        f"{_PATCH_REMOTE}/{name}"
        for name in ("magisk", "magiskboot", "magiskinit", "init-ld", "boot_patch.sh")
    )
    _execute(("adb", "-s", serial, "shell", f"chmod 755 {names}"))
    patched = _execute(
        (
            "adb",
            "-s",
            serial,
            "shell",
            (
                f"cd {_PATCH_REMOTE} && BOOTMODE=true sh ./boot_patch.sh "
                f"{_STOCK_BOOT_REMOTE}"
            ),
        )
    )
    if not patched.ok:
        raise console.VmError("Magisk boot_patch.sh failed on guest")
    remote = f"{_PATCH_REMOTE}/new-boot.img"
    if not _execute(("adb", "-s", serial, "pull", remote, str(out))).ok:
        raise console.VmError(
            f"failed to pull patched boot image from guest (expected {remote})"
        )
    _execute(("adb", "-s", serial, "shell", cleanup))
    console.say(f"patched boot image: {out}")


def _flash_boot(guest: android.Android, image: Path) -> None:
    """Reboot the guest to fastboot and flash the patched boot image."""
    serial = android.adb_serial(guest.vm)
    fastboot = android.fastboot_serial(guest.vm)
    console.say(
        f"rebooting to fastboot on {serial} (VM: Recovery → Advanced → Enter fastboot "
        "if needed)..."
    )
    _execute(("adb", "-s", serial, "reboot", "bootloader"))
    android.wait_fastboot(guest, timeout=_FASTBOOT_TIMEOUT)
    if not _execute(("fastboot", "-s", fastboot, "flash", "boot", str(image))).ok:
        raise console.VmError(f"fastboot flash boot failed on {fastboot}")
    _execute(("fastboot", "-s", fastboot, "reboot"))
    console.say("flashed Magisk boot image; waiting for system boot...")


def _install_apk(guest: android.Android, apk: Path) -> None:
    """Install the Magisk APK, retrying while the guest is still booting."""
    serial = android.adb_serial(guest.vm)
    android.wait_boot_completed(guest, timeout=_BOOT_COMPLETED_TIMEOUT)
    console.say(f"installing Magisk APK on {serial}...")
    for attempt in range(_INSTALL_ATTEMPTS):
        if _execute(("adb", "-s", serial, "install", "-r", str(apk))).ok:
            return
        if attempt + 1 < _INSTALL_ATTEMPTS:
            console.say(
                "Magisk APK install not ready yet (guest may still be booting); "
                "retrying..."
            )
            guest.poll(_RETRY_SECONDS)
            try:
                android.wait_boot_completed(guest, timeout=_SIDELOAD_TIMEOUT)
            except android.NotReady:
                continue
    raise console.VmError(
        "failed to install Magisk APK; tap Allow USB debugging and retry"
    )


def _wait_su(guest: android.Android, *, timeout: float) -> bool:
    """Wait for Magisk su to start answering after the APK install."""
    elapsed = 0.0
    while elapsed < timeout:
        if _has_magisk_su(guest):
            return True
        guest.poll(_SU_POLL_SECONDS)
        elapsed += _SU_POLL_SECONDS
    return False


def _magisk(resolved: context.Context, guest: android.Android) -> None:
    """Install Magisk on a booted Lineage guest, patching and flashing its boot image."""
    serial = android.adb_serial(guest.vm)
    android.wait_authorized(guest, timeout=_AUTHORIZED_TIMEOUT)
    state = _state(guest)
    if state != _DEVICE:
        raise console.VmError(
            f"Magisk requires booted system (adb state device), got: {state}"
        )
    build = android.getprop(guest.vm, "ro.build.display.id")
    if "gsi" in build.lower():
        raise console.VmError(
            f"Magisk install targets Lineage only (detected: {build}); boot Lineage, "
            "not GSI"
        )
    if _has_magisk_su(guest):
        console.say(f"Magisk su is already available on {serial}")
    else:
        boot = _boot_image(resolved, guest)
        apk = _magisk_apk(resolved, guest)
        patched = _src(resolved, _PATCHED_BOOT)
        _patch_boot(resolved, guest, boot, patched, apk)
        _flash_boot(guest, patched)
        try:
            android.wait_boot_completed(guest, timeout=_FLASH_BOOT_COMPLETED_TIMEOUT)
        except android.NotReady as exc:
            raise console.VmError(
                "timed out waiting for boot after Magisk flash; complete setup wizard "
                "and tap Allow USB debugging"
            ) from exc
        _install_apk(guest, apk)
        console.say(
            "next: open Magisk app on VM; complete environment-fix if prompted, then "
            "re-run --magisk"
        )
        if not _wait_su(guest, timeout=_SU_TIMEOUT):
            raise console.VmError(
                "Magisk su not available; open Magisk app on VM, then retry --magisk"
            )
    console.say(f"Magisk installed on {serial}; next: --root")


def _root(guest: android.Android) -> None:
    """Enable Developer options and ``persist.sys.root_access`` on a booted guest."""
    serial = android.adb_serial(guest.vm)
    android.wait_authorized(guest, timeout=_AUTHORIZED_TIMEOUT)
    state = _state(guest)
    if state != _DEVICE:
        raise console.VmError(
            f"rooted debugging requires booted system (adb state device), got: {state}"
        )
    if not _has_magisk_su(guest):
        raise console.VmError("rooted debugging requires Magisk su; run --magisk first")
    _restore_debuggable(guest)
    settings = (
        "settings put global development_settings_enabled 1 && "
        "settings put global adb_enabled 1"
    )
    if not _run_root(guest, settings):
        raise console.VmError(
            "failed to enable Developer options and USB debugging via settings"
        )
    guest.poll(_SETTLE_SECONDS)
    if not _run_root(guest, f"resetprop persist.sys.root_access {_ROOT_ACCESS}"):
        raise console.VmError("failed to apply persist.sys.root_access on guest")
    _persist_root_props(guest)
    _verify_root_props(guest)
    if not _has_magisk_su(guest):
        raise console.VmError("Magisk su not available after rooted debugging apply")
    _smoke_test_development(guest)
    console.say(
        f"rooted debugging enabled on {serial} (Magisk su, "
        f"persist.sys.root_access={_ROOT_ACCESS}); next: --fake-wifi"
    )


def _restore_debuggable(guest: android.Android) -> None:
    """Repair ``ro.debuggable=1`` a prior broken ``--root`` left on a user build."""
    if _su_getprop(guest, "ro.debuggable") != "1":
        return
    console.say("repairing ro.debuggable (was 1; restoring 0 for user build)...")
    if not _run_root(guest, "resetprop ro.debuggable 0"):
        raise console.VmError("failed to restore ro.debuggable to 0")


def _persist_root_props(guest: android.Android) -> None:
    """Install the Magisk boot script that re-applies the root property."""
    script = files.render(
        _guest_payload("root-props.sh"), {"__ROOT_ACCESS__": _ROOT_ACCESS}
    )
    command = (
        f"printf '%s' {shlex.quote(script)} > {_ROOT_PROPS_SERVICE} && "
        f"chmod 755 {_ROOT_PROPS_SERVICE}"
    )
    if not _run_root(guest, command):
        raise console.VmError(
            f"failed to persist root props boot script at {_ROOT_PROPS_SERVICE}"
        )


def _verify_root_props(guest: android.Android) -> None:
    """Verify the two properties a rooted user build must report."""
    access = _su_getprop(guest, "persist.sys.root_access")
    if access != _ROOT_ACCESS:
        raise console.VmError(
            f"persist.sys.root_access is {access} (expected {_ROOT_ACCESS}) after --root"
        )
    debuggable = _su_getprop(guest, "ro.debuggable")
    if debuggable != "0":
        raise console.VmError(
            f"ro.debuggable is {debuggable} (expected 0) after --root; re-run --root to "
            "repair"
        )


def _smoke_test_development(guest: android.Android) -> None:
    """Open the Developer options activity and refuse a property write failure."""
    serial = android.adb_serial(guest.vm)
    argv = (
        "adb",
        "-s",
        serial,
        "shell",
        "am start -a android.settings.APPLICATION_DEVELOPMENT_SETTINGS",
    )
    _execute(argv)
    guest.poll(_SETTLE_SECONDS)
    logcat = _execute(("adb", "-s", serial, "logcat", "-d", "-t", "30")).stdout
    if "failed to set system property" in logcat:
        raise console.VmError(
            "Developer options smoke test failed (Settings property write error); "
            "ro.debuggable must stay 0"
        )


def _fake_wifi(guest: android.Android) -> None:
    """Create ``wlan0`` through the ``virt_wifi`` module on ``eth0``."""
    _authorized_or_error(guest, "fake Wi-Fi")
    if not _has_magisk_su(guest):
        raise console.VmError("fake Wi-Fi requires Magisk su; run --magisk first")
    serial = android.adb_serial(guest.vm)
    _require_su(guest)
    boot = _guest_payload("fake-wifi-boot.sh")
    setup = _guest_body(boot, payload="fake-wifi-boot.sh")
    if _su_link(guest, "wlan0"):
        console.say(f"wlan0 already present on {serial} (VirtWifi already joined)")
    else:
        console.say(
            f"loading virt_wifi and creating wlan0 on {serial} (ADB will reconnect)..."
        )
        if not _run_root(guest, _async_guest_command(setup)):
            _diagnostics(guest)
            raise console.VmError("failed to start fake Wi-Fi setup on guest")
        if not _wait_virt_wifi(guest, timeout=_VIRT_WIFI_TIMEOUT):
            _diagnostics(guest)
            raise console.VmError(
                "ADB or wlan0 did not become ready after fake Wi-Fi setup"
            )
    persist = (
        "mkdir -p /data/adb/service.d && "
        f"printf '%s' {shlex.quote(boot)} > {_FAKE_WIFI_SERVICE} && "
        f"chmod 755 {_FAKE_WIFI_SERVICE}"
    )
    if _run_root(guest, persist):
        console.say(f"persisted fake Wi-Fi startup at {_FAKE_WIFI_SERVICE}")
    else:
        console.warn(
            "could not persist fake Wi-Fi script (Magisk service.d may be "
            "unavailable); re-run after reboot if needed"
        )
    console.say(f"fake Wi-Fi enabled on {serial}")


def _fake_wifi_revert(guest: android.Android) -> None:
    """Remove the persisted fake Wi-Fi and restore ``eth0``."""
    _authorized_or_error(guest, "fake Wi-Fi revert")
    serial = android.adb_serial(guest.vm)
    _require_su(guest)
    console.say(f"reverting fake Wi-Fi on {serial}...")
    had_wlan0 = _su_link(guest, "wlan0")
    _run_root(guest, f"rm -f {_FAKE_WIFI_SERVICE}")
    if had_wlan0:
        revert = _guest_body(
            _guest_payload("fake-wifi-revert.sh"), payload="fake-wifi-revert.sh"
        )
        _run_root(guest, _async_guest_command(revert))
        if not _wait_root(guest, timeout=_ADB_RECOVER_TIMEOUT):
            console.warn(
                f"ADB did not recover within {_ADB_RECOVER_TIMEOUT:g}s after revert; if "
                f"commands hang, run: adb disconnect {serial} && adb connect {serial}"
            )
    elif _su_link(guest, "eth0"):
        console.say(f"wlan0 already absent; eth0 is up on {serial}")
    console.say(f"fake Wi-Fi reverted on {serial}")


def _authorized_or_error(guest: android.Android, described: str) -> None:
    """Wait for authorized ADB, reporting the step that needed it on a timeout."""
    try:
        android.wait_authorized(guest, timeout=_AUTHORIZED_TIMEOUT)
    except android.NotReady as exc:
        raise console.VmError(
            f"{described} requires booted Lineage with authorized ADB"
        ) from exc
