"""The user registry assembled from the ``src/users/`` domain files.

``src/scripts/lib/load-user-registry.sh`` merges each user's domain files over
``src/users/default/`` with a shallow object merge, resolves the host-keyed
scalars, and projects one fixed per-user shape. This module is that assembly
without bash or ``jq``, so a Python command reads the registry on any host,
Windows included.

The rules are the shell's, including the places they surprise: the merge is one
level deep, so a nested object in a user file replaces the default's whole,
``jq``'s ``//`` substitutes on ``false`` as well as on ``null``, and a missing
domain file contributes nothing at all.

``src/modules/lib/users-registry.nix`` carries the same rules for its own
consumer, and ``src/platforms/Windows/modules/Load-UserRegistry.ps1`` runs this
module rather than a fourth copy of them.
"""

from collections.abc import Mapping, Sequence
from pathlib import Path
from types import MappingProxyType
from typing import cast

from nucleus.core import jsonio
from nucleus.core.jsonio import JSON

"""Public API of this module."""
__all__ = ("RegistryError", "assemble")

"""The keys a host-keyed scalar carries, exactly the three hosts nucleus provisions."""
_HOST_KEYS = frozenset({"MacBook", "NixOS", "Windows"})


class RegistryError(Exception):
    """The user registry cannot be assembled from the named tree."""


def assemble(root: Path, host: str) -> Mapping[str, JSON]:
    """Assemble the user registry under ``root`` for ``host``.

    ``root`` is a checkout: its ``src/users`` holds ``default/`` beside one
    directory per user. The result is keyed by username and ends with
    ``primaryUser``, the single user whose ``isPrimary`` is true, else null.
    """
    users_root = root / "src" / "users"
    if not users_root.is_dir():
        raise RegistryError(f"users root not found: {users_root}")
    default_root = users_root / "default"
    assembled: dict[str, JSON] = {}
    # WHY sorted: the shell's glob expanded in the locale's collation order, and
    # a registry's key order is its user order.
    for path in sorted(users_root.iterdir()):
        if not path.is_dir() or path.name == "default":
            continue
        assembled[path.name] = _user(path.name, users_root, default_root, host)
    assembled["primaryUser"] = _primary(assembled)
    return MappingProxyType(assembled)


def _primary(assembled: Mapping[str, JSON]) -> JSON:
    """Return the one username whose ``isPrimary`` is exactly true, else null."""
    primaries = [
        name
        for name, entries in assembled.items()
        # WHY the strict test: `jq` compared with `== true`, so a truthy string
        # or a number never made a user primary.
        if (entry := _object(entries)) is not None and entry.get("isPrimary") is True
    ]
    return primaries[0] if len(primaries) == 1 else None


def _user(
    name: str, users_root: Path, default_root: Path, host: str
) -> Mapping[str, JSON]:
    """Return user ``name``'s projected entry."""
    profile = _profile(_merged(name, users_root, default_root, "profile"), host)
    dev_repos = _dev_repos(_merged(name, users_root, default_root, "dev-repos"), host)
    windows = _fields(_merged(name, users_root, default_root, "windows"))
    symlinks = _fields(_merged(name, users_root, default_root, "symlinks"))
    return MappingProxyType(
        {
            "isPrimary": _fallback(profile.get("isPrimary"), False),
            "homeDirectory": _fallback(profile.get("homeDirectory"), None),
            "cloudDrives": _cloud_drives(
                _merged(name, users_root, default_root, "cloud-drives"), host
            ),
            "symlinks": _fallback(symlinks.get("symlinks"), []),
            "devRepos": dev_repos,
            "envVars": _merged(name, users_root, default_root, "env-vars"),
            "iCloudExclusions": _merged(
                name, users_root, default_root, "icloud-exclusions"
            ),
            "jellyfin": _merged(name, users_root, default_root, "jellyfin"),
            "passwordStore": _merged(name, users_root, default_root, "password-store"),
            "services": _merged(name, users_root, default_root, "services"),
            "vmGuest": _merged(name, users_root, default_root, "vm-guest"),
            "dscConfigFiles": _fallback(windows.get("dscConfigFiles"), []),
            "description": _fallback(windows.get("description"), ""),
        }
    )


def _merged(
    name: str, users_root: Path, default_root: Path, domain: str
) -> Mapping[str, JSON] | None:
    """Return ``domain``'s shallow merge of the default file and the user's file.

    The merge is ``jq -s 'add'``: a key the user file carries is taken whole, so
    a nested object there is not merged into the default's. ``$schema`` is
    dropped because it describes the file, not the registry. ``None`` is the
    merge of only-null files, which the shell emitted as a JSON null.
    """
    documents = [
        _document(path)
        for path in (
            default_root / f"{domain}.json",
            users_root / name / f"{domain}.json",
        )
        if path.is_file()
    ]
    if not documents:
        return {}
    if all(document is None for document in documents):
        return None
    merged: dict[str, JSON] = {}
    for document in documents:
        if document is not None:
            merged.update(document)
    merged.pop("$schema", None)
    return merged


def _fields(merged: Mapping[str, JSON] | None) -> Mapping[str, JSON]:
    """Return ``merged`` as the object a ``jq`` filter saw.

    ``jq`` read a null merge as a value with no members, so ``has`` answered
    false and ``.symlinks`` was null. This is that view of it.
    """
    return {} if merged is None else merged


def _document(path: Path) -> Mapping[str, JSON] | None:
    """Return the JSON object ``path`` holds, or ``None`` when the file is null.

    ``jq -s 'add'`` treats a null file as the identity of the merge; any other
    non-object reached the shell as a hard ``jq`` error and does here.
    """
    value = jsonio.read(path)
    if value is None:
        return None
    body = _object(value)
    if body is None:
        raise RegistryError(f"{path}: a user domain file must hold a JSON object")
    return body


def _profile(merged: Mapping[str, JSON] | None, host: str) -> Mapping[str, JSON]:
    """Return ``merged`` with a host-keyed ``homeDirectory`` resolved.

    The shell resolved ``homeDirectory`` whenever it was an object, without the
    all-host-keys test the other scalars get, so an object with a fourth key
    still resolved to null.
    """
    merged = _fields(merged)
    directory = _object(merged.get("homeDirectory"))
    if directory is None:
        return merged
    return {**merged, "homeDirectory": directory.get(host)}


def _cloud_drives(merged: Mapping[str, JSON] | None, host: str) -> Mapping[str, JSON]:
    """Return ``merged`` projected to mounts, replicas, and replica gc."""
    merged = _fields(merged)
    return {
        "mounts": [_mount(item, host) for item in _array(merged.get("mounts"))],
        "replicas": [_mount(item, host) for item in _array(merged.get("replicas"))],
        # WHY unchanged: the shell wrote `.replicaGc // {}`, which never rewrote
        # a value that was present, so this only substitutes on null and false.
        "replicaGc": _fallback(merged.get("replicaGc"), {}),
    }


def _mount(item: JSON, host: str) -> JSON:
    """Return one mount or replica with its four host-keyed fields resolved."""
    entry = _object(item)
    if entry is None:
        return item
    resolved = dict(entry)
    for field in ("localPath", "enable", "readWrite"):
        if field in resolved:
            resolved[field] = _resolved(resolved[field], host)
    timer = _object(resolved.get("fallbackTimer"))
    if timer is not None and "enable" in timer:
        resolved["fallbackTimer"] = {
            **timer,
            "enable": _resolved(timer["enable"], host),
        }
    return resolved


def _dev_repos(merged: Mapping[str, JSON] | None, host: str) -> Mapping[str, JSON]:
    """Return ``merged`` with each repository's host-keyed ``target`` resolved."""
    merged = _fields(merged)
    repositories: list[JSON] = []
    for item in _array(merged.get("repositories")):
        entry = _object(item)
        if entry is not None and "target" in entry:
            repositories.append({**entry, "target": _resolved(entry["target"], host)})
        else:
            repositories.append(item)
    # WHY always written: `jq` assigned `.repositories` unconditionally, so a
    # domain without the key still carries an empty array.
    return {**merged, "repositories": repositories}


def _resolved(value: JSON, host: str) -> JSON:
    """Return ``value``'s ``host`` entry when every key it has is a host key.

    A host-keyed object that lacks ``host`` resolves to null, as ``.[$host]``
    did; anything that is not such an object is returned untouched.
    """
    body = _object(value)
    if body is None or not all(key in _HOST_KEYS for key in body):
        return value
    return body.get(host)


def _fallback(value: JSON | None, default: JSON) -> JSON:
    """Return ``value`` unless it is null or false, in which case ``default``.

    This is ``jq``'s ``//``, which substitutes on ``false`` as well as on null.
    """
    return default if value is None or value is False else value


def _object(value: JSON | None) -> Mapping[str, JSON] | None:
    """Return ``value`` as a string-keyed object, or ``None`` when it is not one."""
    if not isinstance(value, Mapping):
        return None
    # WHY the cast: the recursive `JSON` alias loses its type arguments.
    return cast("Mapping[str, JSON]", value)


def _array(value: JSON | None) -> tuple[JSON, ...]:
    """Return the items ``jq``'s ``map`` iterated, or nothing when there are none.

    ``// []`` substituted on null and false. An object iterated as its values,
    which is what ``.[]`` does to one, and a string or number is refused because
    ``jq`` refused to iterate it and the assembly then failed.
    """
    body = _object(value)
    if body is not None:
        return tuple(body.values())
    if isinstance(value, Sequence) and not isinstance(value, str):
        # WHY the cast: the recursive `JSON` alias loses its type arguments.
        return tuple(cast("Sequence[JSON]", value))
    if value is None or value is False:
        return ()
    raise RegistryError(
        f"a list-shaped domain field holds {jsonio.dumps(value).strip()}"
    )
