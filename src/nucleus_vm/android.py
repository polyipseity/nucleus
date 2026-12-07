"""Android guest access over ADB and fastboot.

The guest is reached through the manifest's forwarded ports, so nothing here
needs a host-specific address: ADB listens on the forward for 5555 and fastboot
on the forward for 5554. Every wait is a poll with a deadline, because a guest
that is still booting answers nothing and a guest that is stuck must not hang the
run.
"""

import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field, replace

from nucleus.core import process
from nucleus_vm import build, console, context, manifest, tools
from nucleus_vm.options import Options

"""Public API of this module."""
__all__ = (
    "Android",
    "NotReady",
    "adb_host_port",
    "adb_serial",
    "fastboot_host_port",
    "fastboot_serial",
    "wait_authorized",
    "wait_boot_completed",
    "wait_fastboot",
    "wait_recovery",
)

"""The guest port ADB forwards."""
_ADB_GUEST_PORT = 5555

"""The guest port fastboot forwards."""
_FASTBOOT_GUEST_PORT = 5554

"""How often a hint repeats while waiting, in seconds."""
_HINT_SECONDS = 30

"""The environment variable that overrides the poll interval."""
_POLL_VARIABLE = "NUCLEUS_VM_ANDROID_POLL_INTERVAL"


class NotReady(RuntimeError):
    """The guest did not reach the required state before the deadline."""


@dataclass(frozen=True, slots=True)
class Android:
    """One Android guest, reached through its forwarded ports."""

    vm: manifest.Vm
    """The manifest entry this guest belongs to."""

    timeout: float = 180
    """The default deadline for every wait, in seconds."""

    poll: Callable[[float], None] = time.sleep
    """The wait, so a test needs no wall clock."""

    interval: float | None = None
    """The poll interval; ``None`` reads the environment override."""

    environ: dict[str, str] = field(default_factory=dict)
    """The environment the poll override is read from."""

    def tick(self) -> float:
        """Return the poll interval, refusing a value that would not sleep."""
        declared = self.interval
        if declared is None:
            raw = self.environ.get(_POLL_VARIABLE)
            declared = float(raw) if raw else 5.0
        if declared <= 0:
            raise console.VmError(
                f"{_POLL_VARIABLE} must be a positive number of seconds: {declared}"
            )
        return declared


def _forward(vm: manifest.Vm, guest_port: int) -> int:
    """Return the host port forwarded to ``guest_port``.

    Raises:
        VmError: When the manifest declares no forward for that guest port, so a
            missing declaration is never mistaken for an unreachable guest.
    """
    for forward in vm.port_forwards:
        if forward.guest_port == guest_port:
            return forward.host_port
    raise console.VmError(
        f"{vm.id} declares no port forward for guest port {guest_port}"
    )


def adb_host_port(vm: manifest.Vm) -> int:
    """Return the host port ADB is reached on."""
    return _forward(vm, _ADB_GUEST_PORT)


def fastboot_host_port(vm: manifest.Vm) -> int:
    """Return the host port fastboot is reached on."""
    return _forward(vm, _FASTBOOT_GUEST_PORT)


def adb_serial(vm: manifest.Vm) -> str:
    """Return the ADB serial naming this guest."""
    return f"localhost:{adb_host_port(vm)}"


def fastboot_serial(vm: manifest.Vm) -> str:
    """Return the fastboot serial naming this guest."""
    return f"tcp:localhost:{fastboot_host_port(vm)}"


def _run(argv: Sequence[str], *, timeout: float) -> tuple[int, str]:
    """Run ``argv`` and return its status and combined output.

    A timeout and a missing tool are both reported as a failed call, because a
    probe only cares whether the answer arrived.
    """
    try:
        completed = process.run(argv, timeout=timeout, check=False)
    except TimeoutError, OSError:
        return 1, ""
    return completed.returncode, f"{completed.stdout}{completed.stderr}"


def _fastboot_state(guest: Android) -> str:
    """Return ``fastboot`` or ``offline`` for this guest.

    WHY a getvar probe rather than ``fastboot devices``: TCP fastboot never
    appears in that listing, so the only evidence is whether a getvar answers.
    """
    serial = fastboot_serial(guest.vm)
    for variable in ("is-userspace", "version"):
        status, output = _run(("fastboot", "-s", serial, "getvar", variable), timeout=8)
        if status == 0 and f"{variable}:" in output:
            return "fastboot"
    return "offline"


def wait_fastboot(guest: Android, *, timeout: float | None = None) -> None:
    """Wait until the guest answers fastboot.

    Raises:
        NotReady: When no answer arrives before the deadline.
    """
    tools.require("fastboot")
    deadline = guest.timeout if timeout is None else timeout
    serial = fastboot_serial(guest.vm)
    if _fastboot_state(guest) == "fastboot":
        console.say(f"guest already in fastboot on {serial}")
        return
    console.say(f"waiting for fastboot on {serial} (timeout {deadline:g}s)...")
    elapsed = 0.0
    last_hint = -float(_HINT_SECONDS)
    while elapsed < deadline:
        if _fastboot_state(guest) == "fastboot":
            return
        if elapsed >= last_hint + _HINT_SECONDS:
            console.say(
                "manual step: in LineageOS Recovery, open Advanced → Enter fastboot"
            )
            last_hint = elapsed
        step = min(guest.tick(), deadline - elapsed)
        guest.poll(step)
        elapsed += step
    raise NotReady(
        f"timed out waiting for fastboot on {serial}; enter fastboot from recovery "
        "and retry"
    )


def _adb_state(guest: Android) -> str:
    """Return the ADB state of this guest, refreshing the connection first."""
    serial = adb_serial(guest.vm)
    # WHY disconnect then connect: a stale unauthorized or recovery entry keeps
    # answering after the guest has moved on, so the entry is dropped first.
    _run(("adb", "disconnect", serial), timeout=8)
    _run(("adb", "connect", serial), timeout=8)
    listed = _run(("adb", "devices"), timeout=8)[1]
    for line in listed.splitlines():
        fields = line.split()
        if len(fields) >= 2 and fields[0] == serial:
            return fields[1]
    state = _run(("adb", "-s", serial, "get-state"), timeout=8)[1].strip()
    return state or "offline"


def _wait_state(
    guest: Android,
    wanted: Sequence[str],
    *,
    timeout: float | None,
    message: str,
    hints: dict[str, str],
) -> None:
    """Wait until the ADB state is one of ``wanted``.

    Raises:
        NotReady: When the deadline passes, naming the state found last.
    """
    tools.require("adb")
    deadline = guest.timeout if timeout is None else timeout
    serial = adb_serial(guest.vm)
    console.say(f"{message} on {serial} (timeout {deadline:g}s)...")
    elapsed = 0.0
    last_hint = -float(_HINT_SECONDS)
    feature = ""
    while elapsed < deadline:
        state = _adb_state(guest)
        feature = state
        if state in wanted:
            return
        hint = hints.get(state)
        if hint is not None and elapsed >= last_hint + _HINT_SECONDS:
            console.say(hint)
            last_hint = elapsed
        step = min(guest.tick(), deadline - elapsed)
        guest.poll(step)
        elapsed += step
    raise NotReady(f"timed out waiting for {message} on {serial} (state: {feature})")


def wait_authorized(guest: Android, *, timeout: float | None = None) -> None:
    """Wait until ADB reports the guest authorized.

    Raises:
        NotReady: When the deadline passes.
    """
    _wait_state(
        guest,
        ("device",),
        timeout=timeout,
        message="authorized ADB",
        hints={
            "unauthorized": (
                "ADB unauthorized — boot LineageOS, enable USB debugging, and tap "
                "Allow on the device"
            ),
            "recovery": (
                "guest is in recovery; boot LineageOS system for this step (Reboot "
                "system now from recovery)"
            ),
            "sideload": (
                "guest is in sideload; boot LineageOS system for this step (Reboot "
                "system now from recovery)"
            ),
        },
    )


def wait_recovery(guest: Android, *, timeout: float | None = None) -> None:
    """Wait until ADB reports the guest in recovery or sideload.

    Raises:
        NotReady: When the deadline passes.
    """
    _wait_state(
        guest,
        ("recovery", "sideload"),
        timeout=timeout,
        message="recovery ADB",
        hints={
            "unauthorized": (
                "ADB unauthorized — in userdebug recovery, enable ADB (Advanced → "
                "Enable ADB)"
            ),
            "device": (
                "guest is booted to system; boot LineageOS Recovery instead (power "
                "off → Reboot to recovery)"
            ),
        },
    )


def getprop(vm: manifest.Vm, name: str) -> str:
    """Return one guest property, with the line endings stripped."""
    status, output = _run(
        ("adb", "-s", adb_serial(vm), "shell", "getprop", name), timeout=8
    )
    return output.replace("\r", "").replace("\n", "") if status == 0 else ""


def wait_boot_completed(guest: Android, *, timeout: float | None = None) -> None:
    """Wait until the guest is authorized and reports a finished boot.

    ``sys.boot_completed=1`` is what package installation needs, so being
    authorized is not enough.

    Raises:
        NotReady: When the deadline passes, naming the last state seen.
    """
    tools.require("adb")
    deadline = guest.timeout if timeout is None else timeout
    serial = adb_serial(guest.vm)
    console.say(f"waiting for booted guest on {serial} (timeout {deadline:g}s)...")
    elapsed = 0.0
    last_hint = -float(_HINT_SECONDS)
    state = ""
    while elapsed < deadline:
        state = _adb_state(guest)
        if state == "device" and getprop(guest.vm, "sys.boot_completed") == "1":
            return
        if elapsed >= last_hint + _HINT_SECONDS:
            console.say(_BOOT_HINTS.get(state, ""))
            last_hint = elapsed
        step = min(guest.tick(), deadline - elapsed)
        guest.poll(step)
        elapsed += step
    raise NotReady(
        f"timed out waiting for boot completion on {serial} (state: {state})"
    )


"""What to say while waiting for a finished boot, per ADB state."""
_BOOT_HINTS = {
    "device": "guest ADB is up but still booting (waiting for sys.boot_completed=1)...",
    "unauthorized": (
        "ADB unauthorized — boot LineageOS, enable USB debugging, and tap Allow on "
        "the device"
    ),
    "recovery": (
        "guest is in recovery; boot LineageOS system for this step (Reboot system "
        "now from recovery)"
    ),
    "sideload": (
        "guest is in sideload; boot LineageOS system for this step (Reboot system "
        "now from recovery)"
    ),
}


def shell(vm: manifest.Vm, command: str) -> tuple[int, str]:
    """Run one guest shell command and return its status and output."""
    return _run(("adb", "-s", adb_serial(vm), "shell", command), timeout=30)


def is_root(vm: manifest.Vm) -> bool:
    """Return whether the guest shell runs as root."""
    status, output = shell(vm, "id -u")
    return status == 0 and output.replace("\r", "").strip() == "0"


def arch_suffix(vm: manifest.Vm) -> str:
    """Return the recovery asset suffix this guest's architecture needs."""
    return "arm64only" if derive_arch(vm.type) == "aarch64" else "x86_64"


def derive_arch(vm_type: str) -> str:
    """Return the CPU architecture a VM type runs.

    The Android types are the only ones needing this, and they name their
    architecture in the type itself.
    """
    lowered = vm_type.lower()
    if "arm64" in lowered or "aarch64" in lowered:
        return "aarch64"
    return "x86_64"


def configure(options: Options) -> int:
    """Apply Android post-provision settings.

    Raises:
        VmError: Always, because the configuration pass needs the guest
            commands in :mod:`nucleus_vm.android_config`, which this slice does
            not port.
    """
    raise console.VmError("android-config is not ported yet")


def upgrade(options: Options) -> int:
    """Re-download an Android guest's system image, discarding guest ``/system``.

    The old overlay belongs to the previous base, so the upgrade is destructive
    to guest ``/system`` state by contract.
    """
    return _rebuild(options, action="upgrade")


def reset(options: Options) -> int:
    """Recreate an Android guest's userdata disk, discarding user state.

    Restricted to Android because the GSI image model is the only one where user
    state can be discarded cleanly.
    """
    return _rebuild(options, action="reset")


def _rebuild(options: Options, *, action: str) -> int:
    """Re-run the Android image build for the one named guest."""
    vm = _single_android(options, action)
    rebuilt = replace(options, arguments=(vm.id,))
    return build.run(rebuilt)


def _single_android(options: Options, action: str) -> manifest.Vm:
    """Return the one Android guest the action names.

    Raises:
        VmError: When no name is given, or the name is not an Android guest.
    """
    if not options.arguments:
        raise console.VmError(f"{action} requires a VM name")
    vm_id = options.arguments[0]
    resolved = context.build(options)
    for vm in resolved.vms:
        if vm.id != vm_id:
            continue
        if vm.type != "Android":
            raise console.VmError(
                f"{action} is only supported for Android VMs "
                f"({vm_id!r} is type {vm.type})"
            )
        return vm
    raise console.VmError(f"VM {vm_id!r} not found in manifest")


def as_android(
    vm: manifest.Vm,
    *,
    timeout: float = 180,
    poll: Callable[[float], None] = time.sleep,
    interval: float | None = None,
    environ: dict[str, str] | None = None,
) -> Android:
    """Return an :class:`Android` view over ``vm``."""
    return Android(
        vm=vm,
        timeout=timeout,
        poll=poll,
        interval=interval,
        environ={} if environ is None else environ,
    )
