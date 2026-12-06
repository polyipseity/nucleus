"""Behavioural tests for `nucleus.core.users`.

Every test builds its own checkout under ``tmp_path``, so no assertion depends
on the real users or on the machine this runs on. A test reads the real tree
only to prove the assembly accepts it.
"""

import json
from collections.abc import Mapping
from pathlib import Path
from typing import cast

import pytest

from nucleus.core import jsonio, users
from nucleus.core.jsonio import JSON

"""Public API of this test module (empty)."""
__all__ = ()


def _checkout(
    root: Path, *, defaults: Mapping[str, JSON], user: str | None, **files: JSON
) -> Path:
    """Write a checkout whose ``src/users`` holds ``defaults`` and one user."""
    users_root = root / "src" / "users" / "default"
    users_root.mkdir(parents=True)
    for name, body in defaults.items():
        (users_root / f"{name}.json").write_text(json.dumps(body), encoding="utf-8")
    if user is not None:
        target = root / "src" / "users" / user
        target.mkdir()
        for name, body in files.items():
            (target / f"{name.replace('_', '-')}.json").write_text(
                json.dumps(body), encoding="utf-8"
            )
    return root


def _entry(document: Mapping[str, JSON], name: str) -> Mapping[str, JSON]:
    """Return the assembled entry for ``name``, asserting it is an object."""
    value = document[name]
    assert isinstance(value, Mapping)
    return cast("Mapping[str, JSON]", value)


def test_a_domain_only_in_default_reaches_the_user(tmp_path: Path) -> None:
    """A user file that does not exist leaves the default's domain whole."""
    root = _checkout(
        tmp_path,
        defaults={"jellyfin": {"$schema": "./x.json", "accounts": [1]}},
        user="tester",
        profile={"isPrimary": True},
    )
    entry = _entry(users.assemble(root, "MacBook"), "tester")
    assert entry["jellyfin"] == {"accounts": [1]}
    assert entry["envVars"] == {}


def test_a_domain_only_in_the_user_stands_alone(tmp_path: Path) -> None:
    """A domain the default does not carry is the user file, schema dropped."""
    root = _checkout(
        tmp_path,
        defaults={},
        user="tester",
        password_store={"$schema": "./x.json", "path": "~/.password-store"},
    )
    entry = _entry(users.assemble(root, "MacBook"), "tester")
    assert entry["passwordStore"] == {"path": "~/.password-store"}


def test_both_files_merge_shallowly_and_the_user_wins(tmp_path: Path) -> None:
    """A key in both is taken from the user file whole, with no recursion."""
    root = _checkout(
        tmp_path,
        defaults={
            "jellyfin": {
                "accounts": [{"name": "default"}],
                "libraries": [{"name": "shared"}],
            }
        },
        user="tester",
        jellyfin={"accounts": [{"name": "mine"}]},
    )
    entry = _entry(users.assemble(root, "MacBook"), "tester")
    assert entry["jellyfin"] == {
        "accounts": [{"name": "mine"}],
        "libraries": [{"name": "shared"}],
    }


def test_a_nested_object_in_the_user_file_replaces_the_default_whole(
    tmp_path: Path,
) -> None:
    """The merge is one level deep, so nested members are never combined."""
    root = _checkout(
        tmp_path,
        defaults={"services": {"nested": {"kept": True, "lost": True}}},
        user="tester",
        services={"nested": {"kept": False}},
    )
    entry = _entry(users.assemble(root, "MacBook"), "tester")
    assert entry["services"] == {"nested": {"kept": False}}


@pytest.mark.parametrize(
    ("host", "expected"),
    [
        ("MacBook", "/Users/tester"),
        ("NixOS", "/home/tester"),
        ("Windows", "C:\\Users\\t"),
    ],
)
def test_home_directory_resolves_to_the_current_host(
    tmp_path: Path, host: str, expected: str
) -> None:
    """Each of the three host keys resolves to its own value."""
    root = _checkout(
        tmp_path,
        defaults={},
        user="tester",
        profile={
            "homeDirectory": {
                "MacBook": "/Users/tester",
                "NixOS": "/home/tester",
                "Windows": "C:\\Users\\t",
            }
        },
    )
    entry = _entry(users.assemble(root, host), "tester")
    assert entry["homeDirectory"] == expected


@pytest.mark.parametrize("host", ["MacBook", "NixOS", "Windows"])
def test_mount_fields_resolve_to_the_current_host(tmp_path: Path, host: str) -> None:
    """localPath, enable, readWrite, and fallbackTimer.enable all resolve."""
    values = {"MacBook": "a", "NixOS": "b", "Windows": "c"}
    root = _checkout(
        tmp_path,
        defaults={},
        user="tester",
        cloud_drives={
            "mounts": [
                {
                    "id": "One",
                    "localPath": values,
                    "enable": {"MacBook": True, "NixOS": False, "Windows": True},
                    "readWrite": {"MacBook": False, "NixOS": True, "Windows": False},
                    "fallbackTimer": {
                        "interval": "daily",
                        "enable": {"MacBook": False, "NixOS": True, "Windows": False},
                    },
                }
            ]
        },
    )
    drives = _entry(users.assemble(root, host), "tester")["cloudDrives"]
    assert isinstance(drives, Mapping)
    mount = cast("Mapping[str, JSON]", drives)["mounts"]
    assert isinstance(mount, list)
    assert mount == [
        {
            "id": "One",
            "localPath": values[host],
            "enable": host != "NixOS",
            "readWrite": host == "NixOS",
            "fallbackTimer": {"interval": "daily", "enable": host == "NixOS"},
        }
    ]


def test_dev_repo_targets_resolve_and_the_key_is_always_present(
    tmp_path: Path,
) -> None:
    """Every repository's ``target`` resolves, and a domain without the key gains []."""
    root = _checkout(
        tmp_path,
        defaults={},
        user="tester",
        dev_repos={
            "repositories": [
                {
                    "name": "one",
                    "target": {"MacBook": "a", "NixOS": "b", "Windows": "c"},
                },
                {"name": "plain", "target": "kept"},
            ]
        },
    )
    document = users.assemble(root, "NixOS")
    assert _entry(document, "tester")["devRepos"] == {
        "repositories": [
            {"name": "one", "target": "b"},
            {"name": "plain", "target": "kept"},
        ]
    }
    other = _checkout(tmp_path / "other", defaults={}, user="tester")
    assert _entry(users.assemble(other, "NixOS"), "tester")["devRepos"] == {
        "repositories": []
    }


def test_a_plain_scalar_stays_untouched(tmp_path: Path) -> None:
    """A string that is not a host-keyed object is passed through as it is."""
    root = _checkout(
        tmp_path,
        defaults={},
        user="tester",
        cloud_drives={"mounts": [{"id": "One", "localPath": "clouds/One"}]},
    )
    entry = _entry(users.assemble(root, "Windows"), "tester")
    drives = entry["cloudDrives"]
    assert isinstance(drives, Mapping)
    assert cast("Mapping[str, JSON]", drives)["mounts"] == [
        {"id": "One", "localPath": "clouds/One"}
    ]


def test_an_object_with_a_non_host_key_is_not_resolved(tmp_path: Path) -> None:
    """One key outside the three host names makes a mount scalar ordinary data."""
    root = _checkout(
        tmp_path,
        defaults={},
        user="tester",
        cloud_drives={
            "mounts": [{"id": "One", "localPath": {"MacBook": "/a", "Other": "/b"}}]
        },
    )
    entry = _entry(users.assemble(root, "MacBook"), "tester")
    drives = entry["cloudDrives"]
    assert isinstance(drives, Mapping)
    assert cast("Mapping[str, JSON]", drives)["mounts"] == [
        {"id": "One", "localPath": {"MacBook": "/a", "Other": "/b"}}
    ]


def test_home_directory_resolves_whenever_it_is_an_object(tmp_path: Path) -> None:
    """The shell resolved this field without the all-host-keys test."""
    root = _checkout(
        tmp_path,
        defaults={},
        user="tester",
        profile={"homeDirectory": {"MacBook": "/a", "Other": "/b"}},
    )
    entry = _entry(users.assemble(root, "MacBook"), "tester")
    assert entry["homeDirectory"] == "/a"
    unsupported = _checkout(
        tmp_path / "other",
        defaults={},
        user="tester",
        profile={"homeDirectory": {"MacBook": "/a"}},
    )
    assert (
        _entry(users.assemble(unsupported, "NixOS"), "tester")["homeDirectory"] is None
    )


def test_no_emitted_domain_carries_a_schema(tmp_path: Path) -> None:
    """``$schema`` describes a file, so it never reaches the registry."""
    root = _checkout(
        tmp_path,
        defaults={
            name: {"$schema": "./x.json"}
            for name in (
                "cloud-drives",
                "dev-repos",
                "env-vars",
                "icloud-exclusions",
                "jellyfin",
                "password-store",
                "profile",
                "services",
                "symlinks",
                "vm-guest",
                "windows",
            )
        },
        user="tester",
        jellyfin={"$schema": "./x.json", "accounts": []},
    )
    document = users.assemble(root, "MacBook")
    text = jsonio.dumps(document)
    assert "$schema" not in text
    assert _entry(document, "tester")["services"] == {}


def test_the_output_shape_and_its_defaults(tmp_path: Path) -> None:
    """A user directory with no files yields the fixed shape and nothing else."""
    root = _checkout(tmp_path, defaults={}, user="tester")
    document = users.assemble(root, "MacBook")
    assert set(document) == {"primaryUser", "tester"}
    assert _entry(document, "tester") == {
        "isPrimary": False,
        "homeDirectory": None,
        "cloudDrives": {"mounts": [], "replicas": [], "replicaGc": {}},
        "symlinks": [],
        "devRepos": {"repositories": []},
        "envVars": {},
        "iCloudExclusions": {},
        "jellyfin": {},
        "passwordStore": {},
        "services": {},
        "vmGuest": {},
        "dscConfigFiles": [],
        "description": "",
    }
    assert document["primaryUser"] is None


def test_the_fixed_shape_takes_symlinks_and_windows_fields(tmp_path: Path) -> None:
    """``symlinks`` is the domain's own key, and windows supplies two scalars."""
    root = _checkout(
        tmp_path,
        defaults={},
        user="tester",
        symlinks={"symlinks": [{"path": "a"}]},
        windows={"dscConfigFiles": ["a.yml"], "description": "primary"},
    )
    entry = _entry(users.assemble(root, "MacBook"), "tester")
    assert entry["symlinks"] == [{"path": "a"}]
    assert entry["dscConfigFiles"] == ["a.yml"]
    assert entry["description"] == "primary"


def test_the_defaults_substitute_on_false_as_well_as_null(tmp_path: Path) -> None:
    """``jq``'s ``//`` fell back on ``false``, so these three follow it."""
    root = _checkout(
        tmp_path,
        defaults={},
        user="tester",
        profile={"isPrimary": False},
        windows={"dscConfigFiles": False, "description": False},
    )
    entry = _entry(users.assemble(root, "MacBook"), "tester")
    assert entry["isPrimary"] is False
    assert entry["dscConfigFiles"] == []
    assert entry["description"] == ""


def test_an_object_of_mounts_is_iterated_as_its_values(tmp_path: Path) -> None:
    """``.[]`` over an object takes its values, in the file's key order."""
    root = _checkout(
        tmp_path,
        defaults={},
        user="tester",
        cloud_drives={
            "mounts": {
                "a": {"id": "A", "localPath": "p"},
                "b": {"id": "B", "localPath": "q"},
            }
        },
    )
    drives = _entry(users.assemble(root, "MacBook"), "tester")["cloudDrives"]
    assert isinstance(drives, Mapping)
    assert cast("Mapping[str, JSON]", drives)["mounts"] == [
        {"id": "A", "localPath": "p"},
        {"id": "B", "localPath": "q"},
    ]


def test_a_replica_gc_that_is_not_an_object_is_passed_through(tmp_path: Path) -> None:
    """The shell never rewrote ``replicaGc``, so a value there stays as written."""
    root = _checkout(
        tmp_path,
        defaults={},
        user="tester",
        cloud_drives={"replicaGc": "weird"},
    )
    drives = _entry(users.assemble(root, "MacBook"), "tester")["cloudDrives"]
    assert isinstance(drives, Mapping)
    assert cast("Mapping[str, JSON]", drives)["replicaGc"] == "weird"


def test_a_string_where_a_list_belongs_is_reported(tmp_path: Path) -> None:
    """``map`` over a string failed the shell's run, so the assembly fails here."""
    root = _checkout(
        tmp_path,
        defaults={},
        user="tester",
        cloud_drives={"mounts": "not-a-list"},
    )
    with pytest.raises(users.RegistryError, match="list-shaped domain field holds"):
        users.assemble(root, "MacBook")


def test_a_null_domain_file_is_the_identity_of_its_merge(tmp_path: Path) -> None:
    """``jq -s 'add'`` dropped a null file, so the other side is what merged."""
    root = _checkout(
        tmp_path,
        defaults={"jellyfin": None},
        user="tester",
        jellyfin={"accounts": [1]},
    )
    assert _entry(users.assemble(root, "MacBook"), "tester")["jellyfin"] == {
        "accounts": [1]
    }


def test_two_null_domain_files_emit_null(tmp_path: Path) -> None:
    """A domain whose every file is null keeps `jq`'s null, not an empty object."""
    root = _checkout(
        tmp_path,
        defaults={"env-vars": None},
        user="tester",
        env_vars=None,
    )
    assert _entry(users.assemble(root, "MacBook"), "tester")["envVars"] is None


def test_a_null_symbol_merge_still_emits_an_empty_list(tmp_path: Path) -> None:
    """``jq`` read a null merge as a value with no members, so ``// []`` applied."""
    root = _checkout(
        tmp_path,
        defaults={"symlinks": None},
        user="tester",
        symlinks=None,
    )
    entry = _entry(users.assemble(root, "MacBook"), "tester")
    assert entry["symlinks"] == []
    assert entry["dscConfigFiles"] == []
    assert entry["description"] == ""


@pytest.mark.parametrize(
    ("primaries", "expected"),
    [((), None), (("one",), "one"), (("one", "two"), None)],
)
def test_primary_user_needs_exactly_one_primary(
    tmp_path: Path, primaries: tuple[str, ...], expected: str | None
) -> None:
    """Zero or two primaries name no primary user."""
    users_root = tmp_path / "src" / "users"
    (users_root / "default").mkdir(parents=True)
    for name in ("one", "two"):
        directory = users_root / name
        directory.mkdir()
        (directory / "profile.json").write_text(
            json.dumps({"isPrimary": name in primaries}), encoding="utf-8"
        )
    assert users.assemble(tmp_path, "MacBook")["primaryUser"] == expected


def test_a_primary_flag_of_any_other_type_is_not_primary(tmp_path: Path) -> None:
    """``jq`` compared with ``== true``, so a truthy string never qualified."""
    root = _checkout(tmp_path, defaults={}, user="tester", profile={"isPrimary": "yes"})
    assert users.assemble(root, "MacBook")["primaryUser"] is None


def test_the_default_directory_is_never_a_user(tmp_path: Path) -> None:
    """``default`` supplies every user and is never keyed as one."""
    root = _checkout(tmp_path, defaults={"jellyfin": {}}, user="tester")
    assert set(users.assemble(root, "MacBook")) == {"primaryUser", "tester"}


def test_a_missing_users_root_is_reported(tmp_path: Path) -> None:
    """A checkout without ``src/users`` has no registry to assemble."""
    with pytest.raises(users.RegistryError, match="users root not found"):
        users.assemble(tmp_path, "MacBook")


def test_a_domain_file_that_is_not_an_object_is_reported(tmp_path: Path) -> None:
    """A domain file must hold an object, and a wrong one fails loudly."""
    root = _checkout(tmp_path, defaults={}, user="tester")
    path = root / "src" / "users" / "tester" / "jellyfin.json"
    path.write_text("[1]", encoding="utf-8")
    with pytest.raises(users.RegistryError, match="must hold a JSON object"):
        users.assemble(root, "MacBook")


def test_the_real_tree_assembles() -> None:
    """The checkout this test runs in satisfies the assembly for every host."""
    root = Path(__file__).resolve().parents[3]
    for host in ("MacBook", "NixOS", "Windows"):
        document = users.assemble(root, host)
        assert "default" not in document
        for name, entries in document.items():
            if name == "primaryUser":
                continue
            assert isinstance(entries, Mapping)
            assert "homeDirectory" in entries
