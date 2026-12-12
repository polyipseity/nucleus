"""Behavioural tests for `nucleus.core.config_merge`."""

import json
from pathlib import Path

import pytest

from nucleus.core import config_merge

"""Public API of this test module (empty)."""
__all__ = ()


def test_an_absent_target_is_created_from_the_managed_keys(tmp_path: Path) -> None:
    """A first apply has no file to preserve, so the managed keys are all of it."""
    target = tmp_path / "nested" / "obsidian.json"

    config_merge.update_object(target, {"promptDelete": False})

    assert target.read_text(encoding="utf-8") == '{"promptDelete":false}'


def test_unmanaged_keys_survive_and_the_newline_the_app_wrote_is_dropped(
    tmp_path: Path,
) -> None:
    """Obsidian's own vault metadata stays, and the file is rewritten compact."""
    target = tmp_path / "obsidian.json"
    target.write_text(
        json.dumps({"vaults": {"a": {"path": "/v"}}, "promptDelete": True}) + "\n",
        encoding="utf-8",
    )

    config_merge.update_object(target, {"promptDelete": False})

    assert target.read_text(encoding="utf-8") == (
        '{"vaults":{"a":{"path":"/v"}},"promptDelete":false}'
    )


def test_a_target_that_is_not_a_json_object_is_refused(tmp_path: Path) -> None:
    """A JSON array cannot carry managed keys, and the merge says so."""
    target = tmp_path / "obsidian.json"
    target.write_text("[]", encoding="utf-8")

    with pytest.raises(config_merge.ConfigMergeError, match="top-level JSON object"):
        config_merge.update_object(target, {"promptDelete": False})


def test_an_empty_target_is_treated_as_an_empty_object(tmp_path: Path) -> None:
    """A zero-length file is what an interrupted app write leaves behind."""
    target = tmp_path / "settings.json"
    target.write_text("", encoding="utf-8")

    config_merge.merge_instance_settings(target, {"instances": {"Default": {}}})

    assert json.loads(target.read_text(encoding="utf-8")) == {
        "instances": {"Default": {}}
    }


def test_the_instance_merge_creates_the_nesting_and_keeps_every_other_key(
    tmp_path: Path,
) -> None:
    """Current instance, theme, and sort method all survive the managed write."""
    target = tmp_path / "settings.json"
    target.write_text(
        json.dumps(
            {
                "current_instance": "Default",
                "instances": {
                    "Default": {
                        "game_folder": "/old",
                        "theme": "dark",
                        "sort_method": "lexicographic",
                    }
                },
            }
        ),
        encoding="utf-8",
    )
    managed = {
        "current_instance": "Default",
        "instances": {"Default": {"game_folder": "/new", "workshop_folder": "/ws"}},
    }

    config_merge.merge_instance_settings(target, managed)

    document = json.loads(target.read_text(encoding="utf-8"))
    instance = document["instances"]["Default"]
    assert instance["game_folder"] == "/new"
    assert instance["workshop_folder"] == "/ws"
    assert instance["theme"] == "dark"
    assert instance["sort_method"] == "lexicographic"
    assert document["current_instance"] == "Default"


def test_the_instance_merge_creates_the_nesting_when_it_is_absent(
    tmp_path: Path,
) -> None:
    """A settings file that declares only the current instance gains the nest."""
    target = tmp_path / "settings.json"
    target.write_text('{"current_instance": "Default"}', encoding="utf-8")

    config_merge.merge_instance_settings(
        target, {"instances": {"Default": {"steam_client_integration": True}}}
    )

    document = json.loads(target.read_text(encoding="utf-8"))
    assert document["instances"]["Default"]["steam_client_integration"] is True
    assert document["current_instance"] == "Default"


def test_a_tilde_inside_the_instance_is_expanded_and_an_absolute_path_is_not(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RimSort never calls ``expanduser``, so the merge has to.

    An absolute path is left exactly as declared, which is the guard against an
    expansion that also rewrites paths the app already resolved.
    """
    # WHY both: ``expanduser`` reads HOME on POSIX and USERPROFILE on Windows,
    # so each names the fixture home on its own host.
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    target = tmp_path / "settings.json"

    config_merge.merge_instance_settings(
        target,
        {
            "instances": {
                "Default": {
                    "steamcmd_install_path": "~/RimSort/data",
                    "config_folder": "/opt/rimsort",
                    "launch_via_steam_protocol": True,
                }
            }
        },
    )

    instance = json.loads(target.read_text(encoding="utf-8"))["instances"]["Default"]
    assert instance["steamcmd_install_path"] == f"{tmp_path}/RimSort/data"
    assert instance["config_folder"] == "/opt/rimsort"
    assert instance["launch_via_steam_protocol"] is True


def test_the_instance_merge_is_idempotent(tmp_path: Path) -> None:
    """A second run leaves the bytes of the first run unchanged."""
    target = tmp_path / "settings.json"
    managed = {"instances": {"Default": {"game_folder": "/game"}}}

    config_merge.merge_instance_settings(target, managed)
    first = target.read_text(encoding="utf-8")
    config_merge.merge_instance_settings(target, managed)

    assert target.read_text(encoding="utf-8") == first


def test_the_instance_file_keeps_the_four_space_sorted_layout(tmp_path: Path) -> None:
    """RimSort saves this layout itself, so a merge that reordered it would churn."""
    target = tmp_path / "settings.json"

    config_merge.merge_instance_settings(
        target, {"instances": {"Default": {"b": 1, "a": 2}}}
    )

    assert target.read_text(encoding="utf-8") == (
        '{\n    "instances": {\n        "Default": {\n'
        '            "a": 2,\n            "b": 1\n        }\n    }\n}\n'
    )


def test_a_node_that_is_not_an_object_is_refused(tmp_path: Path) -> None:
    """The merge will not replace a scalar it would have to descend through."""
    target = tmp_path / "settings.json"
    target.write_text('{"instances": "Default"}', encoding="utf-8")

    with pytest.raises(config_merge.ConfigMergeError, match="'instances'"):
        config_merge.merge_instance_settings(target, {"instances": {"Default": {}}})


def test_managed_settings_without_the_instance_object_merge_only_the_top_level(
    tmp_path: Path,
) -> None:
    """A declaration that names no instance still carries its top-level keys."""
    target = tmp_path / "s.json"

    config_merge.merge_instance_settings(target, {"current_instance": "Default"})

    assert json.loads(target.read_text(encoding="utf-8")) == {
        "current_instance": "Default",
        "instances": {"Default": {}},
    }


def test_a_declared_instance_that_is_not_an_object_is_refused(tmp_path: Path) -> None:
    """A scalar where the managed instance belongs cannot be merged into one."""
    with pytest.raises(config_merge.ConfigMergeError, match="instances.Default"):
        config_merge.merge_instance_settings(
            tmp_path / "s.json", {"instances": {"Default": "Default"}}
        )


def test_the_ini_reader_skips_comments_blanks_and_keys_outside_a_section() -> None:
    """Only a key declared inside a section becomes an upsert pair."""
    document = (
        "orphan=1\n"
        "[application]\n"
        "version=2.13.3.final0\n"
        "\n"
        "; a comment\n"
        "# another\n"
        "[setting]\n"
        "  spaced  =  a=b  \n"
        "novalue\n"
        "empty=\n"
    )

    assert config_merge.read_ini_pairs(document) == (
        ("application", "version", "2.13.3.final0"),
        ("setting", "spaced", "  a=b  "),
        ("setting", "empty", ""),
    )


def test_an_existing_key_is_replaced_in_place_inside_its_section() -> None:
    """The assignment keeps its position, so the file's order is stable."""
    lines = ("[setting]", "alpha=1", "beta=2", "[other]", "beta=3")

    updated = config_merge.upsert_ini_value(
        lines, section="setting", key="beta", value="9"
    )

    assert updated == ("[setting]", "alpha=1", "beta=9", "[other]", "beta=3")


def test_a_new_key_lands_at_the_end_of_its_section_not_at_the_end_of_the_file() -> None:
    """Writing past the next header would put the key in the wrong section."""
    lines = ("[setting]", "alpha=1", "[other]", "beta=3")

    updated = config_merge.upsert_ini_value(
        lines, section="setting", key="gamma", value="4"
    )

    assert updated == ("[setting]", "alpha=1", "gamma=4", "[other]", "beta=3")


def test_an_absent_section_is_appended_with_its_assignment() -> None:
    """A file that never declared the section still receives the key."""
    updated = config_merge.upsert_ini_value(
        ("[other]", "beta=3"), section="General", key="gpgExecutable", value="/nix/gpg"
    )

    assert updated == ("[other]", "beta=3", "[General]", "gpgExecutable=/nix/gpg")


def test_a_duplicate_key_line_collapses_to_one_assignment() -> None:
    """Two lines for the key become the single line the upsert writes."""
    updated = config_merge.upsert_ini_value(
        ("[General]", "k=1", "k=2"), section="General", key="k", value="3"
    )

    assert updated == ("[General]", "k=3")


def test_a_second_header_for_the_section_takes_the_assignment() -> None:
    """The key belongs to the section body that opens first, as the awk wrote it."""
    updated = config_merge.upsert_ini_value(
        ("[General]", "a=1", "[General]", "b=2"), section="General", key="k", value="3"
    )

    assert updated == ("[General]", "a=1", "k=3", "[General]", "b=2")


def test_the_writer_creates_an_absent_file_with_the_declared_section(
    tmp_path: Path,
) -> None:
    """The first write is the header and the assignment, and nothing else."""
    target = tmp_path / "IJHack" / "QtPass.conf"

    config_merge.write_ini_pairs(target, (("General", "passStore", "/store/"),))

    assert target.read_text(encoding="utf-8") == "[General]\npassStore=/store/\n"


def test_the_writer_keeps_every_unmanaged_line_of_an_existing_file(
    tmp_path: Path,
) -> None:
    """QtPass's own UI state is the reason this is a merge, so it must survive."""
    target = tmp_path / "QtPass.conf"
    target.write_text(
        "[General]\ngpgExecutable=/usr/bin/gpg\nlastUpdate=2024\n", encoding="utf-8"
    )

    config_merge.write_ini_pairs(
        target,
        (
            ("General", "gpgExecutable", "/nix/store/gpg"),
            ("General", "passStore", "/p/"),
        ),
    )

    assert target.read_text(encoding="utf-8") == (
        "[General]\ngpgExecutable=/nix/store/gpg\nlastUpdate=2024\npassStore=/p/\n"
    )


def test_two_sections_are_written_in_one_pass(tmp_path: Path) -> None:
    """Picard's managed document spans sections, so both must land."""
    target = tmp_path / "Picard.ini"

    config_merge.write_ini_pairs(
        target,
        (("setting", "album_tags", "true"), ("application", "version", "2.13")),
    )

    assert target.read_text(encoding="utf-8") == (
        "[setting]\nalbum_tags=true\n[application]\nversion=2.13\n"
    )


def test_the_qsettings_escape_doubles_a_backslash_before_it_escapes_a_newline() -> None:
    """A template value is the case that needs both, in that order."""
    assert config_merge.escape_qsettings_value("a\\b\nc") == "a\\\\b\\nc"
    assert config_merge.escape_qsettings_value("login\nurl\n") == "login\\nurl\\n"
