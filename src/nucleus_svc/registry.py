"""The service registry: host filtering, name resolution, and prefix expansion.

A prefix-match entry stands in for one runtime service per configured mount or
live instance, so every consumer expands it the same way: :func:`live_targets`
for a listing, :func:`gate_targets` for the enable pass that clears the gates in pre-apply.
"""

import os
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from nucleus.core import jsonio, services, stream, users
from nucleus_svc import console, context, entries, health_records, supervisor

"""Public API of this module."""
__all__ = (
    "Registry",
    "Row",
    "configured_mounts",
    "firing_kind",
    "gate_targets",
    "live_targets",
    "scope_of",
    "scope_of_document",
    "scope_of_entry",
    "uses_system_launchd",
)

"""Every service type the shared host filter accepts."""
_ACCEPTED_TYPES = frozenset(
    {
        "macos-launchctl",
        "nixos-systemctl",
        "windows-native",
        "windows-schtask",
        "windows-user-autostart",
    }
)

"""The firing models the services schema enum declares."""
_FIRING_KINDS = frozenset({"daemon", "timer"})


@dataclass(frozen=True, slots=True)
class Row:
    """One line of registry resolution: a service, an instance, or a name error."""

    key: str
    display: str
    entry: Mapping[str, jsonio.JSON]
    instance: str
    row_class: str
    firing_kind: str
    """The service firing model: ``daemon`` or ``timer``; empty on an error row."""

    @property
    def is_error(self) -> bool:
        """Return whether the row names a service the registry does not hold."""
        return self.row_class == "error"

    @property
    def error(self) -> str:
        """Return the error text of an error row."""
        message = self.entry.get("error")
        return message if isinstance(message, str) else ""


@dataclass(frozen=True, slots=True)
class Registry:
    """The host-filtered registry plus the mounts a prefix-match entry expands to."""

    document: Mapping[str, jsonio.JSON]
    host: str
    mounts: tuple[jsonio.JSON, ...]
    sudo_prefix: tuple[str, ...]

    @classmethod
    def load(cls, host: str, *, sudo_prefix: Sequence[str]) -> Registry:
        """Read, host-filter, and validate the registry, expanding its mounts once."""
        document = _for_host(context.services_document(), host, context.services_json())
        expands = False
        for value in document.values():
            if _host_entry(value).get("prefixMatch") is True:
                expands = True
                break
        mounts = configured_mounts(host) if expands else ()
        return cls(
            document=document,
            host=host,
            mounts=mounts,
            sudo_prefix=tuple(sudo_prefix),
        )

    def resolve(self, names: Sequence[str]) -> tuple[Row, ...]:
        """Return the rows ``names`` select, or every registry row when none is named."""
        if not names:
            rows: list[Row] = []
            for key, value in self.document.items():
                rows.extend(self._expand(key, value))
            return tuple(rows)
        rows = []
        for name in names:
            if name in self.document:
                rows.extend(self._expand(name, self.document[name]))
                continue
            rows.append(self._resolve_instance(name))
        return tuple(rows)

    def mount_point(
        self, prefix_entry: Mapping[str, jsonio.JSON], instance: str
    ) -> str:
        """Return the mount point ``instance`` mounts, or the empty string."""
        home = os.environ.get("HOME", "")
        if not home:
            return ""
        suffix = services.instance_suffix(prefix_entry, instance)
        for mount in self.mounts:
            declared = context.object_of(mount)
            if declared is None or declared.get("id") != suffix:
                continue
            local_path = declared.get("localPath")
            if isinstance(local_path, str) and local_path:
                return f"{home.rstrip('/')}/{local_path}"
            return ""
        return ""

    def _expand(self, key: str, value: jsonio.JSON) -> tuple[Row, ...]:
        """Return every row one registry entry stands for."""
        display = _display(value)
        platform = _host_entry(value)
        kind = firing_kind(value)
        if platform.get("prefixMatch") is not True:
            return (Row(key, display, platform, key, "live", firing_kind=kind),)
        live = supervisor.live_instances(platform, self.sudo_prefix)
        configured = entries.configured_instance_ids(platform, self.mounts)
        rows: list[Row] = [
            _instance_row(key, display, platform, instance, "live", kind)
            for instance in live
        ]
        rows.extend(
            _instance_row(key, display, platform, instance, "configured", kind)
            for instance in configured
            if instance not in live
        )
        if not live and not configured:
            rows.append(Row(key, display, platform, key, "pseudo", kind))
        return tuple(rows)

    def _resolve_instance(self, name: str) -> Row:
        """Resolve a concrete instance id through the entry whose prefix it carries."""
        found: tuple[str, jsonio.JSON, Mapping[str, jsonio.JSON]] | None = None
        for key, value in self.document.items():
            platform = _host_entry(value)
            if platform.get("prefixMatch") is not True:
                continue
            prefix = entries.text(platform, "service")
            if prefix and name.startswith(prefix):
                found = (key, value, platform)
                break
        if found is None:
            return _error_row(name, "service not found in registry")
        key, value, platform = found
        kind = firing_kind(value)
        if name in supervisor.live_instances(platform, self.sudo_prefix):
            return _instance_row(key, _display(value), platform, name, "live", kind)
        for expected in entries.configured_instance_ids(platform, self.mounts):
            if expected == name:
                return _instance_row(
                    key, _display(value), platform, name, "configured", kind
                )
        prefix = entries.text(platform, "service")
        return _error_row(
            name, f"no such instance with prefix '{prefix}', run 'nucleus svc list'"
        )


def live_targets(host: str, *, sudo_prefix: Sequence[str]) -> tuple[str, ...]:
    """Return every concrete target ``host`` declares, expanding live instances."""
    document = _for_host(context.services_document(), host, context.services_json())
    targets: list[str] = []
    for key, value in document.items():
        instances = supervisor.live_instances(_host_entry(value), sudo_prefix)
        targets.extend(instances if instances else (key,))
    return tuple(targets)


def gate_targets(
    root: Path,
    host: str,
    *,
    report: stream.Report | None = None,
    stage: str = "apply",
) -> tuple[str, ...]:
    """Return the ids the pre-apply enable pass clears for ``host``.

    A prefix-match row contributes one id per live instance and nothing when none
    is live: a configured-only instance has no unit to enable, and the row's own
    key names no unit either. Every other row contributes its key. The registry
    is read from ``root`` rather than the recorded checkout, because the apply
    clears gates for the tree it is about to build.

    Raises:
        SvcError: When the registry is missing, unreadable, or names a service
            type no host filter accepts.
    """
    document = _document_at(root / "src" / "nucleus_svc" / "services.json", host)
    targets: list[str] = []
    for key, value in document.items():
        entry = _host_entry(value)
        if entry.get("prefixMatch") is not True:
            targets.append(key)
            continue
        targets.extend(supervisor.live_instances(entry, report=report, stage=stage))
    return tuple(targets)


def uses_system_launchd(registry: Registry, names: Sequence[str]) -> bool:
    """Return whether the selected rows need privileged launchd access."""
    document = registry.document
    if not names:
        return any(
            _is_system_launchd(document, key, value) for key, value in document.items()
        )
    for name in names:
        if name in document and _is_system_launchd(document, name, document[name]):
            return True
        for key, value in document.items():
            platform = _host_entry(value)
            if (
                not _is_system_launchd(document, key, value)
                or platform.get("prefixMatch") is not True
            ):
                continue
            prefix = entries.text(platform, "service")
            if prefix and name.startswith(prefix):
                return True
    return False


def _is_system_launchd(
    document: Mapping[str, jsonio.JSON], key: str, value: jsonio.JSON
) -> bool:
    """Return whether one registry value is a system-scope launchd entry."""
    platform = _host_entry(value)
    return platform.get("type") == "macos-launchctl" and (
        scope_of_document(document, key) == "system"
    )


def scope_of_document(
    document: Mapping[str, jsonio.JSON], target: str
) -> health_records.Scope:
    """Return the scope ``target`` runs under in a services document.

    ``target`` resolves as an exact registry key or as an instance of a
    prefix-match entry. A document may be the host-filtered registry shape or
    the raw services document, whose host entry is read for the current host.
    The declared scope must be ``user`` or ``system``; an unresolved row or an
    unknown scope is an error rather than a silent default.

    Raises:
        SvcError: When no row declares ``target`` or its scope is unknown.
    """
    host_entry = _scope_entry(document, target)
    scope = host_entry.get("scope")
    if scope == "user":
        return "user"
    if scope == "system":
        return "system"
    raise console.SvcError(
        f"service {target!r} declares scope {scope!r}, expected 'user' or 'system'"
    )


def scope_of(registry: Registry, target: str) -> health_records.Scope:
    """Return the scope ``target`` runs under in ``registry``'s document."""
    return scope_of_document(registry.document, target)


def scope_of_entry(entry: Mapping[str, jsonio.JSON]) -> health_records.Scope:
    """Return the scope one registry host entry declares.

    The declared scope must be ``user`` or ``system``; a missing or unknown
    scope is an error rather than a silent default.

    Raises:
        SvcError: When the host entry declares no recognized scope.
    """
    value = entry.get("scope")
    if value == "user":
        return "user"
    if value == "system":
        return "system"
    raise console.SvcError(
        f"service row declares scope {value!r}, expected 'user' or 'system'"
    )


def _scope_entry(
    document: Mapping[str, jsonio.JSON], target: str
) -> Mapping[str, jsonio.JSON]:
    """Return the host entry of ``target`` from an exact or prefix-match row."""
    if target in document:
        host_entry = _scope_host_entry(document[target])
        if host_entry is None:
            raise console.SvcError(
                f"service {target!r} has no host entry for {context.host_name()}"
            )
        return host_entry
    for value in document.values():
        host_entry = _scope_host_entry(value)
        if host_entry is None or host_entry.get("prefixMatch") is not True:
            continue
        service_prefix = entries.text(host_entry, "service")
        task_prefix = entries.text(host_entry, "taskPath")
        if (service_prefix and target.startswith(service_prefix)) or (
            task_prefix and target.startswith(task_prefix)
        ):
            return host_entry
    raise console.SvcError(f"cannot resolve the scope of {target!r}: no registry row")


def _scope_host_entry(
    value: jsonio.JSON,
) -> Mapping[str, jsonio.JSON] | None:
    """Return one row's host entry from a filtered or raw services document."""
    service = context.object_of(value)
    if service is None:
        return None
    filtered = context.object_of(service.get("hostEntry"))
    if filtered is not None:
        return filtered
    hosts = context.object_of(service.get("hosts"))
    if hosts is None:
        return None
    return context.object_of(hosts.get(context.host_name()))


def _for_host(
    document: Mapping[str, jsonio.JSON], host: str, path: Path
) -> Mapping[str, jsonio.JSON]:
    """Return the registry rows ``host`` declares, refusing an unsupported type."""
    if not path.is_file():
        sys.stderr.write(f"services registry not found at {path}\n")
        raise console.SvcError(f"cannot read services registry at {path}")
    filtered: dict[str, jsonio.JSON] = {}
    for key, value in document.items():
        service = context.object_of(value)
        if service is None:
            continue
        hosts = context.object_of(service.get("hosts"))
        if hosts is None or host not in hosts:
            continue
        declared = context.object_of(hosts.get(host))
        if declared is None or declared.get("type") == "omitted":
            continue
        svc_type = declared.get("type")
        if not isinstance(svc_type, str) or svc_type not in _ACCEPTED_TYPES:
            sys.stderr.write(f"unsupported service type {svc_type} in {path}\n")
            raise console.SvcError(f"cannot read services registry at {path}")
        filtered[key] = {
            "displayName": service.get("displayName"),
            "description": service.get("description"),
            "network": service.get("network"),
            "firing": service.get("firing"),
            "hostEntry": declared,
        }
    return filtered


def _document_at(path: Path, host: str) -> Mapping[str, jsonio.JSON]:
    """Read and host-filter the registry at ``path``, refusing a document no filter accepts.

    Raises:
        SvcError: When ``path`` is unreadable, is not a JSON object, or carries
            a service type the host filter does not know.
    """
    try:
        document = jsonio.read(path)
    except (OSError, ValueError) as error:
        raise console.SvcError(f"cannot read services registry at {path}") from error
    object_document = context.object_of(document)
    if object_document is None:
        sys.stderr.write(f"{path}: not a JSON object\n")
        raise console.SvcError(f"cannot read services registry at {path}")
    return _for_host(object_document, host, path)


def configured_mounts(host: str) -> tuple[jsonio.JSON, ...]:
    """Return the invoking user's configured cloud mounts for ``host``.

    The registry is ``nucleus.core.users``, which reads the domain files under
    ``src/users`` directly, so the expansion never depends on a shell on PATH.
    """
    try:
        registry = users.assemble(context.repository_root(), host)
    except users.RegistryError as error:
        raise console.SvcError(f"cannot read the user registry for {host}") from error
    invoking = context.invoking_user()
    if invoking is None:
        return ()
    user = context.object_of(registry.get(invoking.name))
    if user is None:
        return ()
    cloud = context.object_of(user.get("cloudDrives"))
    if cloud is None:
        return ()
    mounts = cloud.get("mounts")
    return tuple(mounts) if isinstance(mounts, list) else ()


def _instance_row(
    key: str,
    display: str,
    platform: Mapping[str, jsonio.JSON],
    instance: str,
    row_class: str,
    firing_kind: str,
) -> Row:
    """Return one expanded prefix-match row."""
    suffix = services.instance_suffix(platform, instance)
    return Row(
        key=key,
        display=f"{display} ({suffix})",
        entry=entries.instance_entry(platform, instance),
        instance=instance,
        row_class=row_class,
        firing_kind=firing_kind,
    )


def _error_row(name: str, message: str) -> Row:
    """Return the row that carries an unresolvable name."""
    return Row(
        key=f"ERROR:{name}",
        display=name,
        entry={"error": message},
        instance=name,
        row_class="error",
        firing_kind="",
    )


def firing_kind(value: jsonio.JSON) -> str:
    """Return one filtered service row's firing model, ``daemon`` when it declares none.

    Only the schema enum values are accepted; a declared value outside the enum is
    an error rather than a silent default. WHY a ``None`` firing is ``daemon``: the
    host filter carries ``firing: None`` for a service that declares the optional
    field not at all, and services.schema.json gives it the default ``daemon``.

    Raises:
        SvcError: When the row declares a firing value outside the schema enum.
    """
    service = context.object_of(value)
    if service is None:
        return "daemon"
    firing = service.get("firing")
    if firing is None:
        return "daemon"
    if isinstance(firing, str) and firing in _FIRING_KINDS:
        return firing
    raise console.SvcError(
        f"service row declares firing {firing!r}, expected 'daemon' or 'timer'"
    )


def _display(value: jsonio.JSON) -> str:
    """Return one registry row's display name."""
    service = context.object_of(value)
    if service is None:
        return ""
    name = service.get("displayName")
    return name if isinstance(name, str) else ""


def _host_entry(value: jsonio.JSON) -> Mapping[str, jsonio.JSON]:
    """Return one host-filtered registry row's host entry."""
    service = context.object_of(value)
    if service is None:
        return dict[str, jsonio.JSON]()
    platform = context.object_of(service.get("hostEntry"))
    return platform if platform is not None else dict[str, jsonio.JSON]()
