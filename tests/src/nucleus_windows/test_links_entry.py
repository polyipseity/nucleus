"""The ``links`` entry point converges the declared Windows symlinks."""

import json

from nucleus_windows import service_entries

"""Public API of this module."""
__all__: tuple[str, ...] = ()


def _registry(tmp_path, name: str, home) -> str:
    """Write a one-user registry tree and return the repo root."""
    default = tmp_path / "src" / "users" / "default"
    default.mkdir(parents=True, exist_ok=True)
    (default / "profile.json").write_text(
        json.dumps(
            {
                "homeDirectory": {
                    "MacBook": "/Users/shared",
                    "NixOS": "/home/shared",
                    "Windows": "C:\\Users\\shared",
                }
            }
        )
    )
    user = tmp_path / "src" / "users" / name
    user.mkdir(parents=True, exist_ok=True)
    (user / "profile.json").write_text(
        json.dumps(
            {
                "homeDirectory": {
                    "MacBook": str(home),
                    "NixOS": str(home),
                    "Windows": str(home),
                },
                "isPrimary": True,
            }
        )
    )
    return str(tmp_path)


def test_links_returns_two_for_an_unknown_label(tmp_path):
    """A mistyped label is a usage error, never a silent convergence of nothing."""
    assert (
        service_entries.links_main(
            [
                "--repo-root",
                _registry(tmp_path, "u", tmp_path / "home"),
                "--user",
                "u",
                "--label",
                "nope",
                "--enabled",
                "true",
            ]
        )
        == 2
    )


def test_links_returns_one_for_a_user_the_registry_lacks(tmp_path):
    """Naming a user the registry does not carry must not converge another's links."""
    assert (
        service_entries.links_main(
            [
                "--repo-root",
                _registry(tmp_path, "u", tmp_path / "home"),
                "--user",
                "ghost",
                "--label",
                "agents-config",
                "--enabled",
                "true",
            ]
        )
        == 1
    )


def test_links_disables_without_a_source(tmp_path):
    """The disable path removes what is there and never needs a source to exist."""
    home = tmp_path / "home"
    home.mkdir()
    assert (
        service_entries.links_main(
            [
                "--repo-root",
                _registry(tmp_path, "u", home),
                "--user",
                "u",
                "--label",
                "agents-config",
                "--enabled",
                "false",
            ]
        )
        == 0
    )


def test_links_reports_an_occupied_destination(tmp_path):
    """A real file where a link belongs fails, so apply never overwrites content."""
    home = tmp_path / "home"
    (home / ".agents" / "agents").mkdir(parents=True)
    (home / ".agents" / "agents" / "kept.txt").write_text("content")
    assert (
        service_entries.links_main(
            [
                "--repo-root",
                _registry(tmp_path, "u", home),
                "--user",
                "u",
                "--label",
                "agents-config",
                "--enabled",
                "true",
            ]
        )
        == 1
    )


def test_links_is_reachable_under_its_service_name(tmp_path):
    """The apply step reaches the entry point by the name it passes."""
    assert (
        service_entries.run(
            [
                "links",
                "--repo-root",
                _registry(tmp_path, "u", tmp_path / "home"),
                "--user",
                "u",
                "--label",
                "nope",
                "--enabled",
                "true",
            ]
        )
        == 2
    )


def test_links_reports_a_malformed_user_record(tmp_path, capsys):
    """A record missing its home directory fails as exit 1, not a TypeError."""
    user = tmp_path / "src" / "users" / "u"
    user.mkdir(parents=True)
    (user / "profile.json").write_text(json.dumps({"isPrimary": True}))
    assert (
        service_entries.links_main(
            [
                "--repo-root",
                str(tmp_path),
                "--user",
                "u",
                "--label",
                "agents-config",
                "--enabled",
                "true",
            ]
        )
        == 1
    )
    assert "homeDirectory" in capsys.readouterr().err


def test_user_records_come_from_the_assembled_domain_registry(tmp_path):
    """Default and user domain files project to records with name and homeDirectory."""
    default = tmp_path / "src" / "users" / "default"
    default.mkdir(parents=True)
    (default / "profile.json").write_text(
        json.dumps(
            {
                "homeDirectory": {
                    "MacBook": "/Users/shared",
                    "NixOS": "/home/shared",
                    "Windows": "C:\\Users\\shared",
                }
            }
        )
    )
    (default / "symlinks.json").write_text(
        json.dumps({"symlinks": [{"path": "a", "target": "b"}]})
    )
    user = tmp_path / "src" / "users" / "tester"
    user.mkdir()
    (user / "profile.json").write_text(
        json.dumps(
            {
                "isPrimary": True,
                "homeDirectory": {
                    "MacBook": "/Users/tester",
                    "NixOS": "/home/tester",
                    "Windows": "C:\\Users\\tester",
                },
            }
        )
    )

    records = service_entries._user_records(tmp_path)

    assert len(records) == 1
    assert records[0]["name"] == "tester"
    assert records[0]["homeDirectory"] == "C:\\Users\\tester"
    assert records[0]["isPrimary"] is True
    assert records[0]["symlinks"] == [{"path": "a", "target": "b"}]
