"""The runtime configuration file: its path, merge, reads, and the one write.

``scripts/config.sh`` owned all of this through ``jq``: the defaults fallback,
the deep merge, the dotted-path walk, and the rewrite that stored JSON-typed
values. This module keeps the same document shapes and rendering, so ``get``,
``set``, and ``list`` print byte-identical text, and it fixes the write so a
deployed or read-only file is never replaced.
"""

import json
import os
from collections.abc import Iterator, Mapping, Sequence
from pathlib import Path
from typing import cast

from nucleus.core import fs
from nucleus.core.jsonio import JSON
from nucleus_config import console, defaults

"""Public API of this module."""
__all__ = (
    "compact",
    "config_path",
    "leaves",
    "listed",
    "merged",
    "merged_text",
    "pretty",
    "render",
    "set_value",
    "value_at",
)

"""The runtime configuration file, relative to ``$HOME``.

WHY the conventional path and not ``<root>/config``: ``nucleus_config``,
``nucleus_apply.history``, the harness bridge scripts, and
``camilladsp-heartbeat`` all read this one path, and no managed symlink deploys
it. Moving the file under the USER root needs a migration (an existing file
would silently stop being read) and a matching Windows change, so the move
belongs to its own change and this one keeps the documented path.
"""
CONFIG_RELATIVE = Path(".local") / "state" / "nucleus" / "config.json"


def config_path() -> Path:
    """Return the one canonical runtime configuration file."""
    return Path.home() / CONFIG_RELATIVE


def merged() -> JSON:
    """Return the defaults with the user's file merged over them.

    Raises:
        ConfigError: When the file cannot be examined, read, or parsed.
    """
    path = config_path()
    if not _present(path):
        return defaults.document()
    return merge(defaults.document(), _load(path))


def merged_text() -> str:
    """Return the whole-document dump ``get`` prints.

    The fallback is the declared text itself, not its re-serialization: ``jq``
    only reformatted a document that came from a file, so a host with no config
    file keeps the inline arrays.

    Raises:
        ConfigError: When the file cannot be examined, read, or parsed.
    """
    path = config_path()
    if not _present(path):
        return defaults.TEXT + "\n"
    return pretty(merged()) + "\n"


def value_at(document: JSON, key: str) -> JSON:
    """Return the value ``key`` names.

    Raises:
        KeyError: When a segment is absent or does not name an object member.
            The shell printed nothing and exited 1 for an unknown key, so the
            caller maps this to that status instead of an error line.
    """
    current = document
    for segment in _segments(key):
        if not isinstance(current, Mapping):
            raise KeyError(key)
        mapping = cast("Mapping[str, JSON]", current)
        if segment not in mapping:
            raise KeyError(key)
        current = mapping[segment]
    return current


def leaves(document: JSON, *, prefix: str = "") -> Iterator[tuple[str, JSON]]:
    """Yield every value with its dotted path, as the shell's ``flat`` walked them.

    An object recurses; an array is a leaf, and an empty object contributes
    nothing, exactly as ``to_entries[]`` over it does in ``jq``.
    """
    if isinstance(document, Mapping):
        mapping = cast("Mapping[str, JSON]", document)
        for key, value in mapping.items():
            nested = key if not prefix else f"{prefix}.{key}"
            yield from leaves(value, prefix=nested)
        return
    yield (prefix, document)


def listed(*, as_json: bool) -> str:
    """Return the ``list`` output: ``key=value`` lines, or one dotted-key object."""
    entries = tuple(leaves(merged()))
    if as_json:
        # WHY the blank line: the shell printed the object through `jq -c` and
        # then an explicit `printf '\n'`, so callers see one empty line after it.
        return compact({key: value for key, value in entries}) + "\n\n"
    return "".join(f"{key}={compact(value)}\n" for key, value in entries)


def render(value: JSON) -> str:
    """Return a string as ``jq -r`` prints it, a container as indented JSON."""
    if isinstance(value, str):
        return value
    if isinstance(value, (Mapping, list)):
        return pretty(value)
    return compact(value)


def pretty(value: JSON) -> str:
    """Return ``value`` indented two spaces with keys in document order."""
    return json.dumps(value, allow_nan=False, ensure_ascii=False, indent=2)


def compact(value: JSON) -> str:
    """Return ``value`` on one line, as ``jq -c`` prints it."""
    return json.dumps(value, allow_nan=False, ensure_ascii=False, separators=(",", ":"))


def merge(base: JSON, override: JSON) -> JSON:
    """Deep-merge ``override`` over ``base`` with ``jq``'s ordering and null rule.

    Two objects merge into the sorted union of their keys, so a document read
    from a file prints in sorted order. A ``null`` override means "unset" and
    leaves the base value in place; any other override replaces it wholesale,
    including an array, and a new subtree keeps the order the file gave it.
    """
    if isinstance(base, Mapping) and isinstance(override, Mapping):
        left = cast("Mapping[str, JSON]", base)
        right = cast("Mapping[str, JSON]", override)
        return {
            key: merge(left.get(key), right.get(key))
            for key in sorted(set(left) | set(right))
        }
    if override is None:
        return base
    return override


def set_value(key: str, raw: str) -> None:
    """Store ``raw`` at ``key``, typed as JSON where it parses as one.

    Raises:
        ConfigError: When the existing file cannot be examined or read, when it
            is not an object, when an intermediate path segment holds a
            non-object value, or when the write cannot complete. Nothing is
            reported as stored in any of them.
    """
    path = config_path()
    existing: JSON = dict[str, JSON]()
    if _present(path):
        existing = _load(path)
    segments = _segments(key)
    if not segments:
        # WHY: `jq` splits "" into no segments, so `set "" value` replaced the
        # whole document instead of creating a key named "".
        _write(path, _typed(raw))
        return
    container = _object(existing, str(path))
    _set_at(container, key, segments, _typed(raw))
    _write(path, container)


def _present(path: Path) -> bool:
    """Return whether anything occupies ``path``, following no symlink.

    Only a genuine absence reads as "no file yet". A path that exists but
    cannot be examined is a failure, not an empty configuration: reading it as
    defaults would let ``set`` rebuild the document from ``{}`` and overwrite a
    file that was merely unreachable at that moment.

    Raises:
        ConfigError: When ``path`` cannot be examined at all, as with an
            unsearchable parent or a stalled mount.
    """
    # WHY `lstat`: it reports a dangling symlink as present, so the read below
    # fails loudly instead of the link reading as an absent file.
    try:
        os.lstat(path)
    except FileNotFoundError:
        # WHY absence: a missing parent directory is a first run, which is the
        # only case that may fall back to the shipped defaults.
        return False
    except OSError as error:
        raise console.ConfigError(f"cannot stat {path}: {error}") from error
    return True


def _load(path: Path) -> JSON:
    """Parse the file at ``path``.

    Raises:
        ConfigError: When the file cannot be read or does not hold valid JSON.
    """
    try:
        text = fs.read_text(path)
    except OSError as error:
        raise console.ConfigError(f"cannot read {path}: {error}") from error
    try:
        parsed: JSON = cast("JSON", json.loads(text, parse_constant=_reject_constant))
    except ValueError as error:
        raise console.ConfigError(f"{path}: invalid JSON: {error}") from error
    return parsed


def _segments(key: str) -> Sequence[str]:
    """Return the path ``key`` names, as ``jq``'s ``split(".")`` returns it."""
    return () if key == "" else tuple(key.split("."))


def _object(document: JSON, source: str) -> dict[str, JSON]:
    """Return ``document`` as a mutable object.

    Raises:
        ConfigError: When ``document`` is any other JSON shape.
    """
    if not isinstance(document, Mapping):
        raise console.ConfigError(
            f"{source}: expected a JSON object, found {_shape(document)}"
        )
    mapping = cast("Mapping[str, JSON]", document)
    return dict(mapping)


def _set_at(
    container: dict[str, JSON], key: str, segments: Sequence[str], value: JSON
) -> None:
    """Store ``value`` at ``segments`` below ``container``, creating missing objects.

    Raises:
        ConfigError: When an intermediate segment holds an array or a scalar.
            ``jq``'s ``setpath`` refused those too instead of replacing them.
    """
    head = segments[0]
    if len(segments) == 1:
        container[head] = value
        return
    child = container.get(head)
    nested: dict[str, JSON]
    if child is None:
        # WHY: an absent key and an explicit null both read as an empty object to
        # `setpath`, so a nested set below either one creates the container.
        nested = {}
    elif isinstance(child, Mapping):
        nested = dict(cast("Mapping[str, JSON]", child))
    else:
        raise console.ConfigError(
            f"{key}: cannot set below '{head}', which holds {_shape(child)}"
        )
    container[head] = nested
    _set_at(nested, key, segments[1:], value)


def _typed(raw: str) -> JSON:
    """Return ``raw`` parsed as JSON, or the raw string when it is not JSON."""
    try:
        return cast("JSON", json.loads(raw, parse_constant=_reject_constant))
    except ValueError:
        return raw


def _reject_constant(name: str) -> JSON:
    """Refuse the non-finite numbers ``json`` accepts and ``jq`` does not.

    Raises:
        ValueError: Always, naming the constant.
    """
    raise ValueError(f"{name} is not valid JSON")


def _shape(value: JSON) -> str:
    """Return the JSON shape of a non-object ``value`` for an error message.

    Every caller has already ruled out an object, so the last branch is null.
    """
    if isinstance(value, bool):
        return "a boolean"
    if isinstance(value, (int, float)):
        return "a number"
    if isinstance(value, str):
        return "a string"
    if isinstance(value, list):
        return "an array"
    return "null"


def _write(path: Path, document: JSON) -> None:
    """Write ``document`` through the deployment target.

    Raises:
        ConfigError: When the target is read-only or the write fails.
    """
    target = _write_target(path)
    # WHY the mode check before the write: replacing a read-only file succeeds
    # whenever its directory is writable, so the rename alone cannot tell a
    # deployed file from a user-owned one.
    if target.exists() and not os.access(target, os.W_OK):
        raise console.ConfigError(
            f"{target} is read-only; refusing to overwrite a deployed file"
        )
    try:
        fs.write_text_atomic(target, pretty(document) + "\n")
    except OSError as error:
        raise console.ConfigError(f"cannot write {target}: {error}") from error


def _write_target(path: Path) -> Path:
    """Return the file a write replaces.

    A symlink deploys a file somewhere else, so the write goes to its target and
    the link survives; anything else is replaced in place.
    """
    if path.is_symlink():
        return Path(os.path.realpath(path))
    return path
