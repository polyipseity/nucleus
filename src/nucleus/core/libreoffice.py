"""LibreOffice's ``registrymodifications.xcu``: the entries, the merge, the removal.

A merge rather than a symlink is the policy here because LibreOffice owns the file
and rewrites it on exit, which would replace a link. The format is the same on
every host, so this module owns it and each host supplies only its profile path:
the POSIX activation names the path per platform, and the Windows apply resolves
the roaming profile below each managed home.

The entry list is the policy: two dialogs are suppressed, the online update check
is disabled, and two optional behaviours follow the overlay.
"""

import xml.etree.ElementTree as ET
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from nucleus.core import fs
from nucleus.core.jsonio import JSON

"""Public API of this module."""
__all__ = (
    "Entry",
    "LibreOfficeError",
    "entries",
    "merge",
    "parse_entries",
    "remove",
)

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


def parse_entries(values: Sequence[str]) -> tuple[Entry, ...]:
    """Return the entries a ``path|name|value`` argument list declares.

    This is the argument form the activation passes, so a triple that does not
    carry exactly two separators is refused rather than merged as a literal path.

    Raises:
        LibreOfficeError: When a value is not a three-part triple.
    """
    declared: list[Entry] = []
    for value in values:
        parts = value.split("|", 2)
        if len(parts) != 3:
            raise LibreOfficeError(f"invalid entry {value!r}: expected path|name|value")
        declared.append(Entry(parts[0], parts[1], parts[2]))
    return tuple(declared)
