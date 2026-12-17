"""Step 08: the service registry agrees with the hosts and with each user's overrides.

The shell step asked ``jq`` six questions of ``services.json`` and one of
``host-platform-registry.json``. They are plain comparisons, so they are plain
Python now, read through :mod:`nucleus.core.jsonio`. Each rule still reports one
line per offending entry, naming the service, the host, and the field, and the
rules run in the order the shell ran them so the output keeps its shape.

The registry's shape is ``services.schema.json``'s job in step 07. This step
answers the questions a schema cannot: whether a host's platform ref matches the
platform registry, whether a scope was chosen, and whether a user's overrides
name services that exist.
"""

from collections.abc import Mapping
from pathlib import Path
from typing import cast

from nucleus.core import jsonio
from nucleus.core.jsonio import JSON
from nucleus_check import report
from nucleus_check.registration import StepContext

"""Public API of this module."""
__all__ = ("run",)

"""The service registry every other file in this step is compared against."""
_SERVICES = Path("src/modules/services.json")

"""The registry that decides which platform each host runs."""
_HOST_PLATFORMS = Path("src/modules/host-platform-registry.json")

"""The tree that holds one override file per user, spelled as the messages print it.

WHY a string, not a ``Path``: every message joins this prefix with ``/``, and a
Windows ``Path`` prints a mixed ``src\\users/me``.
"""
_USERS = "src/users"

"""The user whose overrides are the defaults rather than an override."""
_DEFAULTS = "default"

"""The host platforms a service entry may name."""
_PLATFORMS = frozenset({"macOS", "NixOS", "Windows"})

"""The supervisor a host entry may declare, ``omitted`` included."""
_KINDS = (
    "macos-launchctl",
    "nixos-systemctl",
    "windows-native",
    "windows-schtask",
    "windows-user-autostart",
    "omitted",
)

"""The field each kind needs to be able to start its service."""
_REQUIRED_FIELD: Mapping[str, str] = {
    "macos-launchctl": "service",
    "nixos-systemctl": "service",
    "windows-native": "service",
    "windows-schtask": "taskPath",
    "windows-user-autostart": "service",
    "omitted": "justification",
}

"""The keys that belong on a platform entry, never on a host entry."""
_HOST_FLAG_KEYS = ("flags", "darwin", "posix", "linux", "win32")


def run(context: StepContext, paths: tuple[str, ...]) -> int:
    """Validate ``services.json`` and each user's overrides, and return the verdict.

    The step declares ``Mode.FULL``, so the runner never starts it in a scoped
    run: every rule here is a property of the registry as a whole, and registry
    content the caller never asked about must not decide a scoped run's verdict.
    ``paths`` is therefore never consulted. Cross-references are skipped when the
    registry itself cannot be read, because every name would then look unknown
    and bury the one error that matters.
    """
    registry, errors = _registry(context)
    if errors == 0:
        errors += _entries(context, registry)
        errors += _per_user(context, registry)
    if errors:
        report.print_step_error(
            context, f"services.json validation failed with {errors} error(s)"
        )
        return 1
    report.print_step_message(context, "services.json validation passed")
    return 0


def _registry(context: StepContext) -> tuple[Mapping[str, JSON], int]:
    """Return the registry object, or an empty one after reporting why it cannot be read."""
    path = context.repo_root / _SERVICES
    if not path.is_file():
        report.print_step_error(context, f"services.json not found at {_SERVICES}")
        return dict[str, JSON](), 1
    try:
        document = jsonio.read(path)
    except (OSError, ValueError) as error:
        report.print_step_error(context, str(error))
        return dict[str, JSON](), 1
    body = _object(document)
    if body is None:
        report.print_step_error(context, f"{_SERVICES}: not a JSON object")
        return dict[str, JSON](), 1
    return body, 0


def _entries(context: StepContext, registry: Mapping[str, JSON]) -> int:
    """Run every structural rule over the registry's service entries."""
    services = _services(registry)
    errors = 0
    if any("platforms" in body for _, body in services):
        report.print_step_error(
            context,
            "services.json: legacy 'platforms' key found — use 'hosts' with platform ref",
        )
        errors += 1
    if any(_carries_flag(value) for _, body in services for _, value in _hosts(body)):
        report.print_step_error(
            context,
            "services.json: host entries must not contain flags — use platform refs "
            "in host-platform-registry.json",
        )
        errors += 1
    errors += _platform_ref_errors(context, services)
    for name, body in services:
        display = body.get("displayName")
        if not isinstance(display, str) or not display:
            report.print_step_error(
                context, f"services.json: '{name}' missing displayName"
            )
            errors += 1
        hosts = _object(body.get("hosts"))
        if hosts is None:
            report.print_step_error(context, f"services.json: '{name}' missing hosts")
            errors += 1
        if not bool(hosts):
            report.print_step_error(
                context, f"services.json: '{name}' has no host entries"
            )
            errors += 1
    for name, body in services:
        for host_name, value in _hosts(body):
            host = _object(value)
            if host is None:
                continue
            kind = _value_or(host, "type", "missing")
            if kind not in _KINDS:
                report.print_step_error(
                    context,
                    f"services.json: '{name}' host '{host_name}' has invalid type "
                    f"'{kind}'",
                )
                errors += 1
            platform = _value_or(host, "platform", "missing")
            if platform not in _PLATFORMS:
                report.print_step_error(
                    context,
                    f"services.json: '{name}' host '{host_name}' has invalid platform "
                    f"'{platform}'",
                )
                errors += 1
            if not _carries_required(host):
                report.print_step_error(
                    context,
                    f"services.json: '{name}' host '{host_name}' missing required "
                    f"fields for type '{kind}'",
                )
                errors += 1
    for name, body in services:
        for host_name, value in _hosts(body):
            host = _object(value)
            if host is None:
                continue
            kind = _value_or(host, "type", "missing")
            scope = _value_or(host, "scope", "")
            if kind == "omitted":
                if scope:
                    report.print_step_error(
                        context,
                        f"services.json: '{name}' host '{host_name}' is omitted but "
                        f"has scope '{scope}'",
                    )
                    errors += 1
            elif kind in _KINDS and scope not in ("user", "system"):
                report.print_step_error(
                    context,
                    f"services.json: '{name}' host '{host_name}' has invalid or "
                    f"missing scope '{scope}'",
                )
                errors += 1
    for name, body in services:
        for host_name, value in _hosts(body):
            host = _object(value)
            if host is None:
                continue
            if _value_or(host, "scope", "") != "user":
                continue
            # WHY the two spellings: a missing justification renders as jq's
            # "null", while an empty string renders as nothing, and both leave a
            # user-scoped service unexplained.
            if _text(host.get("justification")) in ("", "null"):
                report.print_step_error(
                    context,
                    f"services.json: '{name}' host '{host_name}' is user-scoped but "
                    "missing justification",
                )
                errors += 1
    return errors


def _platform_ref_errors(
    context: StepContext,
    services: tuple[tuple[str, Mapping[str, JSON]], ...],
) -> int:
    """Report every host entry whose platform disagrees with the platform registry."""
    registry = _platform_registry(context)
    if registry is None:
        return 1
    hosts = _object(registry.get("hosts"))
    if hosts is None:
        report.print_step_error(context, f"{_HOST_PLATFORMS}: 'hosts' is not an object")
        return 1
    mismatched = False
    for _, body in services:
        for host_name, value in _hosts(body):
            host = _object(value)
            if host is None:
                continue
            entry = _object(hosts.get(host_name))
            declared = None if entry is None else entry.get("platform")
            if host.get("platform") != declared:
                mismatched = True
    if mismatched:
        report.print_step_error(
            context,
            "services.json: host platform ref does not match "
            "host-platform-registry.json",
        )
        return 1
    return 0


def _platform_registry(context: StepContext) -> Mapping[str, JSON] | None:
    """Return the platform registry, or ``None`` after reporting why it cannot be read."""
    path = context.repo_root / _HOST_PLATFORMS
    if not path.is_file():
        report.print_step_error(context, f"{_HOST_PLATFORMS} not found")
        return None
    try:
        document = jsonio.read(path)
    except (OSError, ValueError) as error:
        report.print_step_error(context, str(error))
        return None
    body = _object(document)
    if body is None:
        report.print_step_error(context, f"{_HOST_PLATFORMS}: not a JSON object")
        return None
    return body


def _per_user(context: StepContext, registry: Mapping[str, JSON]) -> int:
    """Report every override that names a service the registry does not declare.

    A key whose ``enable`` is set to any non-null value counts as a reference,
    including ``false``: turning a service off is still naming it.
    """
    names = frozenset(registry)
    errors = 0
    for path in sorted((context.repo_root / _USERS).glob("*/services.json")):
        user = path.parent.name
        if user == _DEFAULTS:
            continue
        try:
            document = jsonio.read(path)
        except (OSError, ValueError) as error:
            report.print_step_error(context, str(error))
            errors += 1
            continue
        body = _object(document)
        if body is None:
            report.print_step_error(
                context, f"{_USERS}/{user}/services.json: not a JSON object"
            )
            errors += 1
            continue
        for service, value in body.items():
            if service.startswith("$"):
                continue
            entry = _object(value)
            if entry is None or entry.get("enable") is None:
                continue
            if service not in names:
                report.print_step_error(
                    context,
                    f"{_USERS}/{user}/services.json: user '{user}' references "
                    f"unknown service '{service}'",
                )
                errors += 1
    return errors


def _services(
    registry: Mapping[str, JSON],
) -> tuple[tuple[str, Mapping[str, JSON]], ...]:
    """Return the service entries in file order, without the leading metadata keys."""
    entries: list[tuple[str, Mapping[str, JSON]]] = []
    for name, value in registry.items():
        if name.startswith("$"):
            continue
        body = _object(value)
        if body is None:
            continue
        entries.append((name, body))
    return tuple(entries)


def _hosts(body: Mapping[str, JSON]) -> tuple[tuple[str, JSON], ...]:
    """Return the service's host entries in file order, empty when it declares none."""
    hosts = _object(body.get("hosts"))
    if hosts is None:
        return ()
    return tuple(hosts.items())


def _carries_flag(value: JSON) -> bool:
    """Return whether a host entry carries a key that belongs on a platform entry."""
    host = _object(value)
    if host is None:
        return False
    return any(name in host for name in _HOST_FLAG_KEYS)


def _carries_required(host: Mapping[str, JSON]) -> bool:
    """Return whether the host entry carries the non-empty field its type needs."""
    kind = host.get("type")
    if not isinstance(kind, str):
        return False
    field = _REQUIRED_FIELD.get(kind)
    if field is None:
        return False
    value = host.get(field)
    return isinstance(value, str) and bool(value)


def _value_or(host: Mapping[str, JSON], name: str, fallback: str) -> str:
    """Return ``host[name]`` as text, or ``fallback`` where jq's ``//`` falls through."""
    value = host.get(name)
    if value is None or value is False:
        return fallback
    return _text(value)


def _text(value: JSON) -> str:
    """Return ``value`` as jq's ``tostring`` renders it, which the messages quote."""
    if isinstance(value, str):
        return value
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    return jsonio.dumps(value).strip()


def _object(value: JSON) -> Mapping[str, JSON] | None:
    """Return ``value`` as a string-keyed object, or ``None`` when it is not one."""
    if not isinstance(value, Mapping):
        return None
    # WHY the cast: narrowing the recursive `JSON` alias's `Mapping` member drops
    # its type arguments, so name the shape the `isinstance` above just proved.
    return cast("Mapping[str, JSON]", value)
