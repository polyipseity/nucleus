"""Merges into a config file an application owns and rewrites.

Every app here keeps runtime state beside the settings the repository manages:
``obsidian.json`` holds vault metadata, ``Picard.ini`` and ``QtPass.conf`` hold
window state, and RimSort's ``settings.json`` holds the theme and sort order. A
symlink would let those app-owned writes reach the repository, so each step
merges its managed keys into the file the app owns and leaves every other byte
alone.

WHY these primitives are not ``nucleus_windows.config_deploy.deploy_merge``:
that one also removes keys, and it writes a different serialization for the same
paths (compact JSON, and one INI section). Both differences are load-bearing for
its Windows callers, and adopting them here would rewrite the POSIX files in a
new format for no behaviour the merge gains. Each primitive below is the shape
its own caller writes.
"""

import json
import os
import re
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import cast

from nucleus.core import fs, jsonio
from nucleus.core.jsonio import JSON

"""Public API of this module."""
__all__ = (
    "ConfigMergeError",
    "escape_qsettings_value",
    "merge_instance_settings",
    "read_ini_pairs",
    "update_object",
    "upsert_ini_value",
    "write_ini_pairs",
)


class ConfigMergeError(RuntimeError):
    """A managed merge could not be applied to an app-owned config."""


"""A run of spaces at either end of an INI key, which the parser drops."""
_INI_KEY_EDGE = re.compile(r"^[ \t]+|[ \t]+$")

"""A line that carries no key: a comment, or nothing at all."""
_INI_SKIP = re.compile(r"^[ \t]*([;#]|$)")

"""A section header, keeping the name inside the brackets."""
_INI_HEADER = re.compile(r"^\[([^\]]+)\][ \t]*$")


def update_object(path: Path, managed: Mapping[str, JSON]) -> dict[str, JSON]:
    """Replace the managed keys at the top level of ``path`` and keep the rest.

    The file is left as compact JSON with no trailing newline, which is what the
    script wrote before the port.

    Raises:
        ConfigMergeError: When the file holds something other than a JSON object.
    """
    document = _read_object(path)
    document.update(managed)
    fs.write_text(path, json.dumps(document, separators=(",", ":")))
    return document


def merge_instance_settings(path: Path, managed: Mapping[str, JSON]) -> dict[str, JSON]:
    """Merge RimSort's managed keys into ``path`` and return the merged document.

    Managed top-level keys replace the ones already there, managed keys under
    ``instances.Default`` replace theirs, and every unmanaged key survives. A
    string value under ``instances.Default`` has its leading ``~`` expanded,
    because RimSort does not call ``expanduser`` and a tilde-prefixed
    ``steamcmd_install_path`` makes it raise ``PermissionError`` at startup.

    The file is written with a four-space indent and sorted keys, which is the
    layout RimSort itself saves, so a re-merge produces no diff.

    Raises:
        ConfigMergeError: When the file or the managed settings do not carry the
            object shape this merge descends through.
    """
    document = _read_object(path)
    instances = _node(document, "instances", path)
    instance = _node(instances, "Default", path)
    declared = _managed_default(managed)
    for key, value in managed.items():
        if key != "instances":
            document[key] = value
    instance.update(declared)
    for key, value in instance.items():
        if isinstance(value, str):
            instance[key] = os.path.expanduser(value)
    fs.write_text(path, json.dumps(document, indent=4, sort_keys=True) + "\n")
    return document


def read_ini_pairs(text: str) -> tuple[tuple[str, str, str], ...]:
    """Return the ``(section, key, value)`` triples a managed INI document declares.

    A line is skipped when it is blank or starts with ``;`` or ``#``, and a
    ``key=value`` line before the first header is skipped because it belongs to
    no section. The key loses surrounding spaces; the value keeps every byte
    after the first ``=``, which is what the Qt values need.
    """
    pairs: list[tuple[str, str, str]] = []
    section = ""
    for line in _split_lines(text):
        if _INI_SKIP.match(line):
            continue
        header = _INI_HEADER.match(line)
        if header is not None:
            section = header.group(1)
            continue
        if not section:
            continue
        separator = line.find("=")
        if separator < 0:
            continue
        key = _INI_KEY_EDGE.sub("", line[:separator])
        if key:
            pairs.append((section, key, line[separator + 1 :]))
    return tuple(pairs)


def write_ini_pairs(path: Path, pairs: Sequence[tuple[str, str, str]]) -> None:
    """Upsert each ``(section, key, value)`` triple into the INI file at ``path``.

    The file is created when absent, and it is replaced through a sibling
    temporary file so a crash cannot leave it half written. Its mode is
    normalised to ``0o644``: the script left a rewritten file at the ``0o600``
    its temporary file was created with, which was an accident of ``mktemp``
    rather than a decision about a config the app itself reads.
    """
    text = fs.read_text(path) if path.exists() else ""
    lines = list(_split_lines(text))
    for section, key, value in pairs:
        lines = list(upsert_ini_value(lines, section=section, key=key, value=value))
    fs.write_text_atomic(path, "\n".join(lines) + "\n")


def upsert_ini_value(
    lines: Sequence[str], *, section: str, key: str, value: str
) -> tuple[str, ...]:
    """Return ``lines`` with ``key=value`` upserted inside ``section``.

    The assignment replaces the first line that already sets ``key`` in the
    section, or lands at the end of the section when the key is new. A section
    that is absent is appended with the assignment after it. Duplicate lines for
    the key collapse to the single one the write produces, and every other line
    survives unchanged.

    The key is matched literally. The awk program this replaces matched it as a
    regular expression, so a key carrying a metacharacter could have replaced an
    unrelated line; no managed key does, and the literal match is the behaviour
    the upsert meant.
    """
    header = f"[{section}]"
    opening = f"{key}="
    written = False
    in_target = False
    seen = False
    output: list[str] = []
    for line in lines:
        if line.startswith("["):
            if in_target and not written:
                output.append(f"{opening}{value}")
                written = True
            in_target = line == header
            seen = seen or in_target
            output.append(line)
            continue
        if in_target and line.startswith(opening):
            if not written:
                output.append(f"{opening}{value}")
                written = True
            continue
        output.append(line)
    if not seen:
        output.append(header)
    if not written:
        output.append(f"{opening}{value}")
    return tuple(output)


def escape_qsettings_value(value: str) -> str:
    """Return ``value`` escaped the way QSettings reads it back from an INI file.

    A backslash is doubled and a newline becomes a literal ``\\n``, in that
    order, matching the ``sed`` program the script ran. QtPass's ``passTemplate``
    is the value that needs it: it is three lines of template text.
    """
    return value.replace("\\", "\\\\").replace("\n", "\\n")


def _read_object(path: Path) -> dict[str, JSON]:
    """Return the JSON object stored at ``path``, or an empty one when absent.

    Raises:
        ConfigMergeError: When the file is not a JSON object.
    """
    if not path.exists():
        return {}
    text = fs.read_text(path)
    if not text.strip():
        return {}
    try:
        document = jsonio.loads(text, source=str(path))
    except ValueError as cause:
        raise ConfigMergeError(str(cause)) from cause
    if not isinstance(document, dict):
        raise ConfigMergeError(f"expected top-level JSON object in {path}")
    # WHY: isinstance proves the object is a dict, but the `JSON` alias loses the
    # key and value types through its other union members.
    return cast("dict[str, JSON]", document)


def _node(parent: dict[str, JSON], key: str, path: Path) -> dict[str, JSON]:
    """Return the object under ``key``, creating it when the key is absent.

    Raises:
        ConfigMergeError: When the key holds something that is not an object,
            because descending through it would discard sibling state.
    """
    if key not in parent:
        created: dict[str, JSON] = {}
        parent[key] = created
        return created
    current = parent[key]
    if not isinstance(current, dict):
        raise ConfigMergeError(f"{path} holds {key!r} that is not an object")
    return cast("dict[str, JSON]", current)


def _managed_default(managed: Mapping[str, JSON]) -> dict[str, JSON]:
    """Return the managed keys under ``instances.Default``, or none when undeclared.

    Raises:
        ConfigMergeError: When a declared ``instances`` or ``Default`` node holds
            something that is not an object.
    """
    instances = managed.get("instances")
    if instances is None:
        return {}
    if not isinstance(instances, dict):
        raise ConfigMergeError("managed settings: 'instances' is not an object")
    # WHY: the `JSON` alias loses the key and value types, so the narrowed
    # mapping is spelled out before it is read.
    instance = cast("Mapping[str, JSON]", instances).get("Default")
    if instance is None:
        return {}
    if not isinstance(instance, dict):
        raise ConfigMergeError("managed settings: 'instances.Default' is not an object")
    return dict(cast("Mapping[str, JSON]", instance))


def _split_lines(text: str) -> tuple[str, ...]:
    """Return the lines of ``text``, without the empty tail a final newline leaves.

    The newline split is deliberate rather than ``str.splitlines``: an INI value
    may carry an escaped control character, and only ``\\n`` ends a line in the
    files these merges read.
    """
    if not text:
        return ()
    return tuple(text.removesuffix("\n").split("\n"))
