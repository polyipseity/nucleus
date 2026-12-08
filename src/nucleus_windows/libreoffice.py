"""The LibreOffice user profile: managed ``registrymodifications.xcu`` entries.

``Sync-LibreOfficeXcu.ps1`` merged a fixed set of registry entries into each
managed user's profile and removed exactly those on disable. A merge rather than a
symlink is the policy here because LibreOffice owns the file and rewrites it on
exit, which would replace a link.

The entry list is the policy: two dialogs are suppressed, the online update check
is disabled, and two optional behaviours follow the overlay.
"""

import sys
import xml.etree.ElementTree as ET
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import cast

from nucleus.core import fs, jsonio, output
from nucleus.core.jsonio import JSON
from nucleus.core.output import Level
from nucleus_windows import config_resolve

"""Public API of this module."""
__all__ = ("Entry", "LibreOfficeError", "converge", "entries", "remove")

"""The command every reported line carries."""
_LABEL = "libreoffice"

"""The OpenOffice registry namespace the profile uses."""
_NAMESPACE = "http://openoffice.org/2001/registry"

"""The namespace map every query below is written against."""
_NS = {"oor": _NAMESPACE}

"""The declaration and doctype every written profile carries."""
_PROLOGUE = (
    '<?xml version="1.0" encoding="UTF-8"?>'
    '<!DOCTYPE oor:items PUBLIC "-//OpenOffice.org//DTD OfficeDocument 1.0//EN" '
    '"items.dtd">'
)

"""The declaration a new profile starts from."""
_HEADER = (
    '<?xml version="1.0" encoding="UTF-8"?>'
    '<!DOCTYPE oor:items PUBLIC "-//OpenOffice.org//DTD OfficeDocument 1.0//EN" '
    '"items.dtd">'
    f'<oor:items xmlns:oor="{_NAMESPACE}"/>'
)

"""The overlay config name the settings are resolved from."""
_CONFIG = "libreoffice"

"""The overlay file below that config."""
_RELATIVE = "libreoffice.json"

"""The profile file, below the user's roaming application data."""
_PROFILE = Path(
    "AppData", "Roaming", "LibreOffice", "4", "user", "registrymodifications.xcu"
)

"""The user profile data fields the overlay can clear."""
_PROFILE_FIELDS: tuple[str, ...] = (
    "c",
    "country",
    "facsimiletelephonenumber",
    "givenname",
    "homephone",
    "initials",
    "l",
    "mail",
    "o",
    "office",
    "organisational-unit",
    "postalcode",
    "position",
    "sn",
    "state",
    "street",
    "telephonenumber",
    "title",
    "url",
)


class LibreOfficeError(RuntimeError):
    """A profile entry could not be merged, so the apply step stops."""


@dataclass(frozen=True, slots=True)
class Entry:
    """One managed ``prop`` and the ``item`` path it belongs to."""

    path: str
    """The ``item`` path, such as ``/org.openoffice.Office.Common/Misc``."""

    name: str
    """The ``prop`` name below that item."""

    value: str
    """The value to write, empty for a cleared field."""


def entries(settings: Mapping[str, JSON]) -> tuple[Entry, ...]:
    """Return the managed entries ``settings`` declares.

    The three fixed suppressions always apply; ``removePersonalInfoOnSave`` and
    ``clearUserProfileData`` add theirs, and ``extraSettings`` is appended last.
    """
    declared: list[Entry] = [
        Entry("/org.openoffice.Office.Common/Misc", "FirstRun", "false"),
        Entry("/org.openoffice.Setup/Product", "WhatsNewDialog", "false"),
        # The in-app updater is redundant when the host manages LibreOffice, and it
        # nags. See onlineupdate.xcd: Jobs/Jobs/UpdateCheck/Arguments.
        Entry(
            "/org.openoffice.Office.Jobs/Jobs/UpdateCheck/Arguments",
            "AutoCheckEnabled",
            "false",
        ),
        Entry(
            "/org.openoffice.Office.Jobs/Jobs/UpdateCheck/Arguments",
            "AutoDownloadEnabled",
            "false",
        ),
    ]
    if settings.get("removePersonalInfoOnSave") is True:
        declared.append(
            Entry(
                "/org.openoffice.Office.Common/Security/Scripting",
                "RemovePersonalInfoOnSaving",
                "true",
            )
        )
    if settings.get("clearUserProfileData") is True:
        declared.extend(
            Entry("/org.openoffice.UserProfile/Data", field, "")
            for field in _PROFILE_FIELDS
        )
    extra = settings.get("extraSettings")
    if isinstance(extra, list):
        for row in extra:
            if not isinstance(row, Mapping):
                raise LibreOfficeError(f"extraSettings row is not an object: {row!r}")
            item = dict(row)
            declared.append(
                Entry(
                    path=str(item.get("path", "")),
                    name=str(item.get("name", "")),
                    value=str(item.get("value", "")),
                )
            )
    return tuple(declared)


def merge(profile: Path, managed: Sequence[Entry]) -> bool:
    """Merge ``managed`` into the profile, creating it when absent.

    Returns whether the file was written, so an unchanged profile is not touched.
    """
    if profile.is_file():
        root = ET.parse(profile).getroot()
        items = _document(root)
    else:
        root = ET.fromstring(_HEADER)
        items = _document(root)
    changed = False
    for entry in managed:
        prop = _find_prop(items, entry.path, entry.name)
        if prop is not None:
            if _set_value(prop, entry.value):
                changed = True
            continue
        item = _ensure_item(items, entry.path)
        prop = ET.SubElement(item, f"{{{_NAMESPACE}}}prop")
        prop.set(f"{{{_NAMESPACE}}}name", entry.name)
        if _set_value(prop, entry.value):
            changed = True
        changed = True
    if changed:
        profile.parent.mkdir(parents=True, exist_ok=True)
        _write(profile, items)
    return changed


def remove(profile: Path, managed: Sequence[Entry]) -> bool:
    """Remove exactly ``managed`` from the profile, and any item left empty."""
    if not profile.is_file():
        return False
    items = _document(ET.parse(profile).getroot())
    changed = False
    for entry in managed:
        for item in items.findall("oor:item", _NS):
            if item.get(f"{{{_NAMESPACE}}}path") != entry.path:
                continue
            for prop in item.findall("oor:prop", _NS):
                if prop.get(f"{{{_NAMESPACE}}}name") != entry.name:
                    continue
                item.remove(prop)
                changed = True
    for item in items.findall("oor:item", _NS):
        if len(item) == 0:
            items.remove(item)
            changed = True
    if changed:
        _write(profile, items)
    return changed


def _find_prop(items: ET.Element, path: str, name: str) -> ET.Element | None:
    """Return the ``prop`` for ``path`` and ``name``, or ``None``."""
    for item in items.findall("oor:item", _NS):
        if item.get(f"{{{_NAMESPACE}}}path") != path:
            continue
        for prop in item.findall("oor:prop", _NS):
            if prop.get(f"{{{_NAMESPACE}}}name") == name:
                return prop
    return None


def _ensure_item(items: ET.Element, path: str) -> ET.Element:
    """Return the ``item`` for ``path``, creating it when absent."""
    for item in items.findall("oor:item", _NS):
        if item.get(f"{{{_NAMESPACE}}}path") == path:
            return item
    item = ET.SubElement(items, f"{{{_NAMESPACE}}}item")
    item.set(f"{{{_NAMESPACE}}}path", path)
    return item


def _set_value(prop: ET.Element, value: str) -> bool:
    """Set the ``value`` below ``prop``, reporting whether it changed."""
    current = prop.find("oor:value", _NS)
    if current is None:
        current = ET.SubElement(prop, f"{{{_NAMESPACE}}}value")
        current.text = value
        return True
    if current.text == value:
        return False
    current.text = value
    return True


def _write(profile: Path, items: ET.Element) -> None:
    """Write the document with its declaration and doctype, as the original did.

    ``ElementTree`` cannot emit the doctype, so the prologue is written here and
    only the ``oor:items`` element comes from the tree.
    """
    ET.register_namespace("oor", _NAMESPACE)
    fs.write_text_atomic(profile, _PROLOGUE + ET.tostring(items, encoding="unicode"))


def _document(root: ET.Element) -> ET.Element:
    """Return the ``oor:items`` element below ``root``, or ``root`` itself."""
    found = root.find("oor:items", _NS)
    return root if found is None else found


def converge(
    users: Iterable[Mapping[str, JSON]],
    repo_root: Path,
    *,
    enabled: bool,
) -> None:
    """Merge or remove each user's managed LibreOffice entries.

    Raises:
        LibreOfficeError: When a user record carries neither a name nor a home
            directory, because the profile cannot be located without them.
    """
    for record in users:
        user = _required(record, "name")
        home = Path(_required(record, "homeDirectory"))
        declared = entries(_settings(user, repo_root))
        if not declared:
            _report(
                Level.NOTICE, f"No managed LibreOffice entries for {user}, skipping."
            )
            continue
        profile = home / _PROFILE
        if enabled:
            merge(profile, declared)
            _report(Level.NOTICE, f"LibreOffice XCU entries synced for {user}.")
            continue
        if not profile.is_file():
            _report(Level.NOTICE, f"LibreOffice XCU cleanup complete for {user}.")
            continue
        remove(profile, declared)
        _report(Level.NOTICE, f"LibreOffice XCU cleanup complete for {user}.")


def _settings(user: str, repo_root: Path) -> Mapping[str, JSON]:
    """Return the overlay settings for ``user``.

    Raises:
        LibreOfficeError: When the overlay is not an object.
    """
    path = config_resolve.resolve_user_config_file(user, _CONFIG, _RELATIVE, repo_root)
    document = jsonio.read(path)
    if not isinstance(document, Mapping):
        raise LibreOfficeError(f"LibreOffice settings are not an object: {path}")
    return cast("Mapping[str, JSON]", document)


def _required(record: Mapping[str, JSON], key: str) -> str:
    """Return ``record[key]`` as a non-empty string.

    Raises:
        LibreOfficeError: When the key is absent, not a string, or blank.
    """
    value = record.get(key)
    if not isinstance(value, str) or not value.strip():
        raise LibreOfficeError(f"a user record carries no {key}")
    return value


def _report(level: Level | None, message: str) -> None:
    """Write one console line for ``message``."""
    output.emit(
        _LABEL,
        message,
        level=level,
        palette=output.palette(),
        stdout=sys.stdout,
        stderr=sys.stderr,
    )
