"""The LibreOffice profile: the entry list, the merge, and the removal."""

import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from nucleus.core import libreoffice

"""Public API of this module."""
__all__: tuple[str, ...] = ()

"""The registry namespace every query below is written against."""
_NS = {"oor": libreoffice._NAMESPACE}


def _values(profile: Path) -> dict[tuple[str, str], str | None]:
    """Return every ``(item path, prop name)`` mapped to its value."""
    found: dict[tuple[str, str], str | None] = {}
    items = libreoffice._document(ET.parse(profile).getroot())
    for item in items.findall("oor:item", _NS):
        path = item.get(f"{{{libreoffice._NAMESPACE}}}path")
        for prop in item.findall("oor:prop", _NS):
            name = prop.get(f"{{{libreoffice._NAMESPACE}}}name")
            value = prop.find("oor:value", _NS)
            found[(str(path), str(name))] = None if value is None else value.text
    return found


def test_the_four_fixed_entries_always_apply():
    """The dialogs and the updater are managed regardless of the overlay."""
    declared = libreoffice.entries({})
    assert [entry.name for entry in declared] == [
        "FirstRun",
        "WhatsNewDialog",
        "AutoCheckEnabled",
        "AutoDownloadEnabled",
    ]


def test_remove_personal_info_adds_one_entry():
    """The overlay's flag adds exactly its own entry."""
    declared = libreoffice.entries({"removePersonalInfoOnSave": True})
    assert declared[-1] == libreoffice.Entry(
        "/org.openoffice.Office.Common/Security/Scripting",
        "RemovePersonalInfoOnSaving",
        "true",
    )


def test_clear_profile_data_empties_every_field():
    """Each declared profile field becomes an empty entry."""
    declared = libreoffice.entries({"clearUserProfileData": True})
    cleared = [entry for entry in declared if entry.path.endswith("UserProfile/Data")]
    assert len(cleared) == len(libreoffice._PROFILE_FIELDS)
    assert {entry.value for entry in cleared} == {""}


def test_extra_settings_are_appended_verbatim():
    """A declared extra keeps its own path, name, and value."""
    declared = libreoffice.entries(
        {"extraSettings": [{"path": "/p", "name": "n", "value": "v"}]}
    )
    assert declared[-1] == libreoffice.Entry("/p", "n", "v")


def test_merge_creates_the_profile_and_writes_the_doctype(tmp_path):
    """A missing profile is created with the declaration and doctype."""
    profile = tmp_path / "user" / "registrymodifications.xcu"
    changed = libreoffice.merge(profile, (libreoffice.Entry("/a", "b", "c"),))
    assert changed
    text = profile.read_text()
    assert text.startswith('<?xml version="1.0" encoding="UTF-8"?>')
    assert "items.dtd" in text
    assert _values(profile) == {("/a", "b"): "c"}


def test_merge_is_idempotent(tmp_path):
    """A profile already carrying every value is not rewritten."""
    profile = tmp_path / "p.xcu"
    declared = (libreoffice.Entry("/a", "b", "c"),)
    libreoffice.merge(profile, declared)
    before = profile.read_text()
    assert libreoffice.merge(profile, declared) is False
    assert profile.read_text() == before


def test_merge_replaces_an_existing_value(tmp_path):
    """A stale value is overwritten, not duplicated."""
    profile = tmp_path / "p.xcu"
    libreoffice.merge(profile, (libreoffice.Entry("/a", "b", "old"),))
    libreoffice.merge(profile, (libreoffice.Entry("/a", "b", "new"),))
    assert _values(profile) == {("/a", "b"): "new"}


def test_merge_adds_a_prop_to_an_existing_item(tmp_path):
    """A second prop on the same path joins the item rather than replacing it."""
    profile = tmp_path / "p.xcu"
    libreoffice.merge(
        profile, (libreoffice.Entry("/a", "b", "1"), libreoffice.Entry("/a", "c", "2"))
    )
    assert _values(profile) == {("/a", "b"): "1", ("/a", "c"): "2"}


def test_remove_drops_the_prop_and_the_emptied_item(tmp_path):
    """Removal takes exactly the managed prop, then the item left with none."""
    profile = tmp_path / "p.xcu"
    libreoffice.merge(profile, (libreoffice.Entry("/a", "b", "1"),))
    assert libreoffice.remove(profile, (libreoffice.Entry("/a", "b", "1"),))
    assert _values(profile) == {}
    assert b"oor:item " not in profile.read_bytes()


def test_remove_preserves_an_unmanaged_prop(tmp_path):
    """A prop this step never wrote survives both the removal and the item."""
    profile = tmp_path / "p.xcu"
    libreoffice.merge(
        profile,
        (libreoffice.Entry("/a", "b", "1"), libreoffice.Entry("/a", "keep", "2")),
    )
    libreoffice.remove(profile, (libreoffice.Entry("/a", "b", "1"),))
    assert _values(profile) == {("/a", "keep"): "2"}


def test_remove_of_an_absent_profile_does_nothing(tmp_path):
    """A profile that does not exist is not created by a cleanup."""
    assert libreoffice.remove(tmp_path / "absent.xcu", ()) is False
    assert not (tmp_path / "absent.xcu").exists()


def test_an_empty_value_is_written_as_an_empty_element(tmp_path: Path) -> None:
    """A cleared field stays an element LibreOffice reads as empty."""
    profile = tmp_path / "p.xcu"
    libreoffice.merge(profile, (libreoffice.Entry("/a", "mail", ""),))
    assert "<oor:value />" in profile.read_text()


def test_an_unmanaged_entry_survives_the_merge(tmp_path: Path) -> None:
    """A prop this step never declared keeps its own value."""
    profile = tmp_path / "p.xcu"
    libreoffice.merge(
        profile,
        (
            libreoffice.Entry("/a", "FirstRun", "true"),
            libreoffice.Entry("/a", "ShowTipOfTheDay", "true"),
        ),
    )
    libreoffice.merge(profile, (libreoffice.Entry("/a", "FirstRun", "false"),))
    assert _values(profile) == {
        ("/a", "FirstRun"): "false",
        ("/a", "ShowTipOfTheDay"): "true",
    }


def test_the_argument_form_is_a_triple() -> None:
    """The activation's ``path|name|value`` strings become entries verbatim."""
    declared = libreoffice.parse_entries(("/a|b|c", "/d|e|"))
    assert declared == (
        libreoffice.Entry("/a", "b", "c"),
        libreoffice.Entry("/d", "e", ""),
    )


def test_a_malformed_argument_is_refused() -> None:
    """A string with the wrong separator count never becomes a literal path."""
    with pytest.raises(libreoffice.LibreOfficeError):
        libreoffice.parse_entries(("/a|b",))
