"""Reading the VM manifest and the live hypervisor's running set.

``src/nucleus_vm/manifests/VMs.json`` is the canonical manifest. The projections stay
lazy: identity is validated when the manifest is read, and a display field is
validated where it is used.
"""

import json
import os
import re
import shutil
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import cast

from nucleus.core import jsonio, stream
from nucleus.core.identity import VM
from nucleus_vm import console

"""Public API of this module."""
__all__ = (
    "PortForward",
    "Vm",
    "find",
    "host_enabled",
    "parse_utm_list",
    "read",
    "require",
    "running_ids",
    "utmctl_path",
)

"""The recursive JSON alias bound to a name for casting only."""
type Document = Mapping[str, jsonio.JSON]

"""The label every VM probe line carries."""
_LABEL = VM.name

"""The environment variable the UTM command may be relocated with."""
_UTMCTL_ENV = "UTMCTL"

"""Where UTM installs ``utmctl`` when the environment names no other path."""
_UTMCTL_DEFAULT = "/Applications/UTM.app/Contents/MacOS/utmctl"

"""The columns ``utmctl list`` must carry."""
_UTM_COLUMNS = ("UUID", "Status", "Name")

"""The rule row ``utmctl list`` prints below its header."""
_UTM_SEPARATOR = re.compile(r"^[-\s]+$")


@dataclass(frozen=True, slots=True)
class PortForward:
    """One manifest port forward, keyed by the guest port that names its service."""

    guest_port: int
    host_port: int


@dataclass(frozen=True, slots=True)
class Vm:
    """One manifest entry: validated identity plus the raw document for its fields."""

    id: str
    type: str
    document: Document

    @property
    def name(self) -> str:
        """Return the display name, or the id when ``name`` is not a string."""
        value = self.document.get("name")
        return value if isinstance(value, str) else self.id

    @property
    def enabled(self) -> bool:
        """Return whether the manifest enables this VM."""
        return self.document.get("enabled") is True

    @property
    def hosts(self) -> tuple[str, ...]:
        """Return the provisioning hosts this VM declares."""
        return _texts(self.document.get("hosts"), f"{self.id}.hosts")

    @property
    def cpus(self) -> int:
        """Return the manifest CPU count."""
        return _count(self.document.get("cpus"), f"{self.id}.cpus")

    @property
    def ram(self) -> str:
        """Return the suffixed RAM size string."""
        return _text(self.document.get("ram"), f"{self.id}.ram")

    @property
    def disk_size(self) -> str:
        """Return the suffixed writable-disk size string."""
        return _text(self.document.get("diskSize"), f"{self.id}.diskSize")

    @property
    def min_image_size(self) -> str:
        """Return the suffixed minimum image size string."""
        return _text(self.document.get("minImageSize"), f"{self.id}.minImageSize")

    @property
    def share_dev_dir(self) -> bool:
        """Return whether the guest shares the development directory."""
        return self.document.get("shareDevDir") is True

    @property
    def sound(self) -> str:
        """Return the manifest sound device."""
        value = self.document.get("sound")
        return value if isinstance(value, str) else ""

    @property
    def hostname(self) -> str:
        """Return the in-guest host name, which must equal ``name``."""
        return _text(self.document.get("hostname"), f"{self.id}.hostname")

    @property
    def mac_address_prefix(self) -> str:
        """Return the MAC address prefix."""
        value = self.document.get("macAddressPrefix")
        return value if isinstance(value, str) else ""

    @property
    def port_forwards(self) -> tuple[PortForward, ...]:
        """Return every manifest port forward in declaration order."""
        value = self.document.get("portForwards")
        if not isinstance(value, Sequence) or isinstance(value, (str, bytes)):
            raise console.VmError(f"{self.id}.portForwards must be a list")
        forwards: list[PortForward] = []
        for index, item in enumerate(value):
            entry = as_object(item)
            if entry is None:
                raise console.VmError(
                    f"{self.id}.portForwards[{index}] must be an object"
                )
            forwards.append(
                PortForward(
                    guest_port=_count(
                        entry.get("guestPort"),
                        f"{self.id}.portForwards[{index}].guestPort",
                    ),
                    host_port=_count(
                        entry.get("hostPort"),
                        f"{self.id}.portForwards[{index}].hostPort",
                    ),
                )
            )
        return tuple(forwards)

    @property
    def block(self) -> Document | None:
        """Return the per-type block, such as ``Android`` or ``Windows``."""
        entry = as_object(self.document.get(self.type))
        return entry


def read(path: Path) -> tuple[Vm, ...]:
    """Return every manifest entry, validating the identity of each one.

    Raises:
        VmError: When the document is missing, malformed, or an entry has no
            string ``id`` or ``type``.
    """
    if not path.is_file():
        console.error(f"manifest not found at {path}")
    try:
        document = jsonio.read(path)
    except (OSError, ValueError) as error:
        raise console.VmError(str(error)) from error
    root = as_object(document)
    if root is None:
        raise console.VmError(f"{path}: the VM manifest is not a JSON object")
    entries = root.get("VMs")
    if not isinstance(entries, Sequence) or isinstance(entries, (str, bytes)):
        raise console.VmError(f"{path}: 'VMs' is not a list")
    vms: list[Vm] = []
    for index, item in enumerate(entries):
        entry = as_object(item)
        if entry is None:
            raise console.VmError(f"{path}: VMs[{index}] is not an object")
        vms.append(
            Vm(
                id=_text(entry.get("id"), f"VMs[{index}].id"),
                type=_text(entry.get("type"), f"VMs[{index}].type"),
                document=entry,
            )
        )
    return tuple(vms)


def find(vms: Sequence[Vm], vm_id: str) -> Vm | None:
    """Return the entry ``vm_id`` names, or ``None`` when the manifest has none."""
    for vm in vms:
        if vm.id == vm_id:
            return vm
    return None


def require(vms: Sequence[Vm], vm_id: str) -> Vm:
    """Return the entry ``vm_id`` names, or abandon the run naming it.

    Raises:
        VmError: When no entry carries that id.
    """
    vm = find(vms, vm_id)
    if vm is None:
        console.error(f"VM '{vm_id}' not found in manifest")
    return vm


def host_enabled(vms: Sequence[Vm], host: str) -> tuple[Vm, ...]:
    """Return the enabled entries whose ``hosts`` field contains ``host``."""
    return tuple(vm for vm in vms if vm.enabled and host in vm.hosts)


def running_ids(host: str, *, platform: str) -> tuple[str, ...]:
    """Return the ids the live hypervisor reports running.

    ``platform`` is ``sys.platform``; tests pass it explicitly. macOS asks Tart
    and then UTM, Linux asks libvirt, and Windows has no running probe.

    Raises:
        VmError: When Tart cannot answer, because every later probe would be a
            guess at the VM's real state.
    """
    if platform == "darwin":
        return _darwin_running_ids()
    if platform == "linux":
        return _linux_running_ids()
    return ()


def utmctl_path() -> str:
    """Return the ``utmctl`` command path, honoring the ``UTMCTL`` override."""
    return os.environ.get(_UTMCTL_ENV) or _UTMCTL_DEFAULT


def as_object(value: jsonio.JSON | None) -> Document | None:
    """Return ``value`` as a string-keyed object, or ``None`` when it is not one."""
    if not isinstance(value, Mapping):
        return None
    # WHY the cast: the recursive `JSON` alias loses its type arguments.
    return cast("Document", value)


def _darwin_running_ids() -> tuple[str, ...]:
    """Return Tart's running names, then the UTM entries that are not stopped."""
    names: list[str] = []
    if shutil.which("tart") is not None:
        completed = stream.run(
            ("tart", "list", "--format", "json"),
            display=stream.Display.HIDDEN,
            reason=stream.HiddenReason.PROTOCOL,
            label=_LABEL,
            check=False,
        )
        if not completed.ok:
            console.error(
                "tart list --format json failed, upgrade Tart to a release that "
                "supports --format json"
            )
        names.extend(_tart_running_names(completed.stdout))
    utmctl = utmctl_path()
    if Path(utmctl).is_file() and os.access(utmctl, os.X_OK):
        completed = stream.run(
            (utmctl, "list"),
            display=stream.Display.HIDDEN,
            reason=stream.HiddenReason.PROTOCOL,
            label=_LABEL,
            check=False,
        )
        if not completed.ok:
            raise console.VmError(
                f"utmctl list failed with status {completed.returncode}"
            )
        names.extend(_utm_running_names(completed.stdout))
    return tuple(names)


def _linux_running_ids() -> tuple[str, ...]:
    """Return the libvirt domains that are running, one name per line."""
    if shutil.which("virsh") is None:
        return ()
    completed = stream.run(
        ("virsh", "list", "--name"),
        display=stream.Display.HIDDEN,
        reason=stream.HiddenReason.PROTOCOL,
        label=_LABEL,
        check=False,
    )
    return tuple(line for line in completed.stdout.splitlines() if line)


def _tart_running_names(text: str) -> tuple[str, ...]:
    """Return the ``Name`` of every Tart entry whose ``Running`` is true."""
    try:
        document = json.loads(text) if text else []
    except json.JSONDecodeError as error:
        raise console.VmError(f"tart list --format json: {error}") from error
    if not isinstance(document, Sequence) or isinstance(document, (str, bytes)):
        raise console.VmError("tart list --format json: expected a JSON array")
    names: list[str] = []
    for item in document:
        entry = as_object(cast("jsonio.JSON", item))
        if entry is None or entry.get("Running") is not True:
            continue
        name = entry.get("Name")
        if isinstance(name, str):
            names.append(name)
    return tuple(names)


def parse_utm_list(output: str) -> tuple[tuple[str, str, str], ...]:
    """Parse ``utmctl list`` into ``(uuid, name, status)`` rows by its header.

    Each non-``Name`` column takes one whitespace-separated token in header
    order, while ``Name`` takes every remaining token joined with one space, so
    an aligned table and a row with single-space separators parse alike.

    Raises:
        VmError: When the header lacks one of the columns the parser returns, or
            a data row has fewer tokens than the header.
    """
    lines = [line for line in output.splitlines() if line.strip()]
    if not lines:
        return ()
    header = lines[0].split()
    missing = [column for column in _UTM_COLUMNS if column not in header]
    if missing:
        raise console.VmError(
            f"utmctl list: header lacks the columns: {', '.join(missing)}"
        )
    name_index = header.index("Name")
    before = header[:name_index]
    after = header[name_index + 1 :]
    rows: list[tuple[str, str, str]] = []
    for line in lines[1:]:
        if _UTM_SEPARATOR.fullmatch(line.strip()):
            continue
        tokens = line.split()
        if len(tokens) < len(header):
            raise console.VmError(
                f"utmctl list: expected {len(header)} columns, got {len(tokens)} "
                f"in row: {line!r}"
            )
        end = len(tokens) - len(after)
        values = dict(zip(before, tokens[:name_index], strict=True))
        for offset, column in enumerate(after):
            values[column] = tokens[end + offset]
        values["Name"] = " ".join(tokens[name_index:end])
        rows.append((values["UUID"], values["Name"], values["Status"]))
    return tuple(rows)


def _utm_running_names(text: str) -> tuple[str, ...]:
    """Return the name of every ``utmctl list`` row not marked stopped."""
    return tuple(
        name for _uuid, name, status in parse_utm_list(text) if status != "stopped"
    )


def _text(value: jsonio.JSON | None, field: str) -> str:
    """Return ``value`` as a string, or abandon the run naming ``field``."""
    if not isinstance(value, str):
        raise console.VmError(f"{field} must be a string")
    return value


def _texts(value: jsonio.JSON | None, field: str) -> tuple[str, ...]:
    """Return ``value`` as a list of strings, or abandon the run naming ``field``."""
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes)):
        raise console.VmError(f"{field} must be a list")
    # WHY the cast: `isinstance` proves a sequence, not the alias's item type.
    entries = cast("Sequence[jsonio.JSON]", value)
    return tuple(_text(item, f"{field}[]") for item in entries)


def _count(value: jsonio.JSON | None, field: str) -> int:
    """Return ``value`` as an integer, or abandon the run naming ``field``."""
    if isinstance(value, bool) or not isinstance(value, int):
        raise console.VmError(f"{field} must be an integer")
    return value
