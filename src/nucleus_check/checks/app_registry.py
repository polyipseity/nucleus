"""Step 15: each app's auto-start mechanism fits the host that declares it.

The shell step read ``apps.json`` and its schema through ``jq`` and compared
them field by field. The comparisons are plain Python now, read through
:mod:`nucleus.core.jsonio`, and they answer the questions ``apps.schema.json``
cannot: whether a platform-prefixed kind sits on its own platform, whether a
mechanism that no script can converge still carries its approval text, and
whether a host that is not launched sets no toggle to lie about it.

Both kind lists come from the schema. A second hardcoded list is what once let
this step reject a kind the schema already accepted, so the enums are read, not
restated.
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

"""The app registry that declares one auto-start mechanism per host."""
_APPS = Path("src/modules/apps.json")

"""The schema that owns both kind enums."""
_SCHEMA = Path("src/modules/apps.schema.json")

"""The kinds that need ``approvalInstructions``, because no script can converge them."""
_APPROVAL_KINDS = ("macos-system-extension", "manual")

"""The kind prefixes and the one platform each may appear on."""
_PLATFORM_PREFIXES = (
    ("macos-", "macOS"),
    ("nixos-", "NixOS"),
    ("windows-", "Windows"),
)

"""The schema definitions that hold the two kind enums, by name."""
_ENUMS = ("autostartKind", "statusIconKind")


def run(context: StepContext, paths: tuple[str, ...]) -> int:
    """Validate ``apps.json`` against its own rules and return the verdict.

    The step declares ``Mode.FULL``, so the runner never starts it in a scoped
    run: an app's mechanism only means something beside the host it is declared
    for, so the step reads the whole registry and ``paths`` is never consulted.
    """
    kinds = _kinds(context)
    if kinds is None:
        return 1
    autostart_kinds, icon_kinds = kinds
    apps, errors = _registry(context)
    if apps is not None:
        errors += _justifications(context, apps)
        errors += _host_rules(context, apps, autostart_kinds)
        errors += _icon_rules(context, apps, icon_kinds)
    if errors:
        report.print_step_error(
            context, f"app registry validation failed with {errors} error(s)"
        )
        return 1
    report.print_step_message(context, "app registry validation passed.")
    return 0


def _kinds(context: StepContext) -> tuple[tuple[str, ...], tuple[str, ...]] | None:
    """Return the two kind enums the schema declares, or ``None`` after reporting why not."""
    path = context.repo_root / _SCHEMA
    document = _read(context, path)
    if document is None:
        return None
    body = _object(document)
    if body is None:
        report.print_step_error(context, f"{_SCHEMA}: not a JSON object")
        return None
    definitions = _object(body.get("definitions"))
    if definitions is None:
        report.print_step_error(context, f"{_SCHEMA}: 'definitions' is not an object")
        return None
    found: list[tuple[str, ...]] = []
    for name in _ENUMS:
        members = _members(context, definitions, name)
        if members is None:
            return None
        found.append(members)
    return found[0], found[1]


def _members(
    context: StepContext, definitions: Mapping[str, JSON], name: str
) -> tuple[str, ...] | None:
    """Return the string members of ``definitions.<name>.enum``."""
    definition = _object(definitions.get(name))
    if definition is None:
        report.print_step_error(
            context, f"{_SCHEMA}: definitions.{name} is not an object"
        )
        return None
    enum = definition.get("enum")
    if not isinstance(enum, list):
        report.print_step_error(
            context, f"{_SCHEMA}: definitions.{name}.enum is not a list"
        )
        return None
    members: list[str] = []
    for item in enum:
        if not isinstance(item, str):
            report.print_step_error(
                context, f"{_SCHEMA}: definitions.{name}.enum holds a non-string"
            )
            return None
        members.append(item)
    return tuple(members)


def _registry(
    context: StepContext,
) -> tuple[tuple[tuple[str, Mapping[str, JSON]], ...] | None, int]:
    """Return the app entries, or ``None`` after reporting why the registry cannot be read."""
    path = context.repo_root / _APPS
    if not path.is_file():
        report.print_step_error(context, f"apps.json not found at {_APPS}")
        return None, 1
    document = _read(context, path)
    if document is None:
        return None, 1
    body = _object(document)
    if body is None:
        report.print_step_error(context, f"{_APPS}: not a JSON object")
        return None, 1
    return _apps(body), 0


def _justifications(
    context: StepContext, apps: tuple[tuple[str, Mapping[str, JSON]], ...]
) -> int:
    """Report every omitted host that does not say why it is omitted."""
    errors = 0
    for name, body in apps:
        for host_name, value in _hosts(body):
            host = _object(value)
            if host is None:
                continue
            if _value_or(host, "type", "missing") != "omitted":
                continue
            if not _carries(host, "justification"):
                report.print_step_error(
                    context,
                    f"apps.json: '{name}' host '{host_name}' is omitted but missing "
                    "justification",
                )
                errors += 1
    return errors


def _host_rules(
    context: StepContext,
    apps: tuple[tuple[str, Mapping[str, JSON]], ...],
    kinds: tuple[str, ...],
) -> int:
    """Check every launched host's toggle, kind, platform, and approval text."""
    errors = 0
    for name, body in apps:
        for host_name, value in _hosts(body):
            host = _object(value)
            if host is None:
                continue
            if _value_or(host, "type", "missing") == "omitted":
                continue
            kind = _value_or(host, "kind", "missing")
            enabled = (
                "missing"
                if "autostartEnabled" not in host
                else _text(host["autostartEnabled"])
            )
            # WHY: nothing launches under a manual kind, so a toggle there lies.
            if kind == "manual":
                if enabled != "missing":
                    report.print_step_error(
                        context,
                        f"apps.json: '{name}' host '{host_name}' kind 'manual' must "
                        "not set autostartEnabled",
                    )
                    errors += 1
            elif enabled not in ("true", "false"):
                report.print_step_error(
                    context,
                    f"apps.json: '{name}' host '{host_name}' autostartEnabled must "
                    f"be boolean (got '{enabled}')",
                )
                errors += 1
            if kind != "missing" and kind not in kinds:
                report.print_step_error(
                    context,
                    f"apps.json: '{name}' host '{host_name}' has invalid kind '{kind}'",
                )
                errors += 1
            platform = _value_or(host, "platform", "missing")
            errors += _platform_error(context, name, host_name, "kind", kind, platform)
            # WHY approvalInstructions: no script can converge these kinds, so
            # that text is the only guidance the manual steps can print.
            if kind in _APPROVAL_KINDS and not _carries(host, "approvalInstructions"):
                report.print_step_error(
                    context,
                    f"apps.json: '{name}' host '{host_name}' kind '{kind}' requires "
                    "approvalInstructions",
                )
                errors += 1
    return errors


def _icon_rules(
    context: StepContext,
    apps: tuple[tuple[str, Mapping[str, JSON]], ...],
    kinds: tuple[str, ...],
) -> int:
    """Check every status icon's kind against the enum and its host's platform."""
    errors = 0
    for name, body in apps:
        for host_name, value in _hosts(body):
            host = _object(value)
            if host is None:
                continue
            declared = host.get("statusIcon")
            if declared is None:
                continue
            icon = _object(declared)
            if icon is None:
                report.print_step_error(
                    context,
                    f"apps.json: '{name}' host '{host_name}' has a statusIcon that "
                    "is not an object",
                )
                errors += 1
                continue
            kind = _value_or(icon, "kind", "missing")
            if kind not in kinds:
                report.print_step_error(
                    context,
                    f"apps.json: '{name}' host '{host_name}' has invalid statusIcon "
                    f"kind '{kind}'",
                )
                errors += 1
            platform = _value_or(host, "platform", "missing")
            errors += _platform_error(
                context, name, host_name, "statusIcon kind", kind, platform
            )
    return errors


def _platform_error(
    context: StepContext,
    name: str,
    host_name: str,
    label: str,
    kind: str,
    platform: str,
) -> int:
    """Report ``kind`` when its platform prefix disagrees with ``platform``.

    WHY derive the platform from the prefix: it stops a macOS-only mechanism
    being declared on Linux or Windows.
    """
    belongs = _platform_of(kind)
    if not belongs or belongs == platform:
        return 0
    report.print_step_error(
        context,
        f"apps.json: '{name}' host '{host_name}' {label} '{kind}' is "
        f"{belongs}-only but the host platform is '{platform}'",
    )
    return 1


def _platform_of(kind: str) -> str:
    """Return the platform a prefixed kind belongs to, empty when it is neutral."""
    for prefix, platform in _PLATFORM_PREFIXES:
        if kind.startswith(prefix):
            return platform
    return ""


def _apps(
    registry: Mapping[str, JSON],
) -> tuple[tuple[str, Mapping[str, JSON]], ...]:
    """Return the app entries in file order, without the leading metadata keys."""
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
    """Return the app's host entries in file order, empty when it declares none."""
    hosts = _object(body.get("hosts"))
    if hosts is None:
        return ()
    return tuple(hosts.items())


def _carries(host: Mapping[str, JSON], name: str) -> bool:
    """Return whether ``host`` carries a non-empty string under ``name``."""
    value = host.get(name)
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


def _read(context: StepContext, path: Path) -> JSON | None:
    """Return the JSON at ``path``, or ``None`` after reporting why it cannot be read."""
    try:
        return jsonio.read(path)
    except (OSError, ValueError) as error:
        report.print_step_error(context, str(error))
        return None


def _object(value: JSON) -> Mapping[str, JSON] | None:
    """Return ``value`` as a string-keyed object, or ``None`` when it is not one."""
    if not isinstance(value, Mapping):
        return None
    # WHY the cast: narrowing the recursive `JSON` alias's `Mapping` member drops
    # its type arguments, so name the shape the `isinstance` above just proved.
    return cast("Mapping[str, JSON]", value)
