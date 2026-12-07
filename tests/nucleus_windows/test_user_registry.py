"""Pin the registry command ``Load-UserRegistry.ps1`` runs.

The assembly itself is `nucleus.core.users` and its own tests cover it. These
tests cover what this module adds: the printed document's shape, the
``--repo-root`` argument, and the three failures that keep the original's text.
"""

import json
from collections.abc import Mapping
from pathlib import Path
from typing import cast

import pytest

from nucleus.core import jsonio
from nucleus.core.jsonio import JSON
from nucleus_windows import user_registry

"""Public API of this test module (empty)."""
__all__ = ()


def _checkout(
    root: Path, *, defaults: Mapping[str, JSON], user: str | None, **files: JSON
) -> Path:
    """Write a checkout whose ``src/users`` holds ``defaults`` and one user."""
    default_root = root / "src" / "users" / "default"
    default_root.mkdir(parents=True)
    for name, body in defaults.items():
        (default_root / f"{name}.json").write_text(json.dumps(body), encoding="utf-8")
    if user is not None:
        target = root / "src" / "users" / user
        target.mkdir()
        for name, body in files.items():
            (target / f"{name.replace('_', '-')}.json").write_text(
                json.dumps(body), encoding="utf-8"
            )
    return root


def _printed(capsys: pytest.CaptureFixture[str]) -> Mapping[str, JSON]:
    """Return the document ``main`` printed, asserting it is an object."""
    value = jsonio.loads(capsys.readouterr().out)
    assert isinstance(value, Mapping)
    return cast("Mapping[str, JSON]", value)


def _user(document: Mapping[str, JSON]) -> Mapping[str, JSON]:
    """Return the single printed user record, asserting it is an object."""
    users = document["users"]
    assert isinstance(users, list)
    assert len(cast("list[JSON]", users)) == 1
    record = cast("list[JSON]", users)[0]
    assert isinstance(record, Mapping)
    return cast("Mapping[str, JSON]", record)


def test_the_document_carries_users_and_the_primary_user(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The printed document is the two keys the PowerShell callers index into."""
    root = _checkout(
        tmp_path,
        defaults={},
        user="tester",
        profile={
            "isPrimary": True,
            "homeDirectory": {"MacBook": "/m", "NixOS": "/n", "Windows": "C:\\u"},
        },
    )
    assert user_registry.main(["--repo-root", str(root)]) == 0
    document = _printed(capsys)
    assert set(document) == {"users", "primaryUser"}
    record = _user(document)
    assert record["name"] == "tester"
    assert record["isPrimary"] is True
    assert document["primaryUser"] == record


def test_a_record_is_named_and_resolved_for_windows(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Every record carries its username and the Windows arm of each host-keyed field."""
    root = _checkout(
        tmp_path,
        defaults={},
        user="tester",
        profile={"homeDirectory": {"MacBook": "/m", "NixOS": "/n", "Windows": "C:\\u"}},
        cloud_drives={
            "mounts": [
                {
                    "id": "One",
                    "localPath": {
                        "MacBook": "a",
                        "NixOS": "b",
                        "Windows": "clouds\\One",
                    },
                }
            ]
        },
    )
    assert user_registry.main(["--repo-root", str(root)]) == 0
    record = _user(_printed(capsys))
    assert record["homeDirectory"] == "C:\\u"
    assert record["cloudDrives"] == {
        "mounts": [{"id": "One", "localPath": "clouds\\One"}],
        "replicas": [],
        "replicaGc": {},
    }
    assert record["devRepos"] == {"repositories": []}


def test_no_primary_user_prints_null(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A registry whose users are all non-primary prints a null primaryUser."""
    root = _checkout(
        tmp_path,
        defaults={},
        user="tester",
        profile={"homeDirectory": {"Windows": "C:\\u"}},
    )
    assert user_registry.main(["--repo-root", str(root)]) == 0
    assert _printed(capsys)["primaryUser"] is None


def test_the_repo_root_argument_selects_the_checkout(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """``--repo-root`` names the tree to assemble, not the module's own checkout."""
    root = _checkout(
        tmp_path,
        defaults={},
        user="tester",
        profile={"homeDirectory": {"Windows": "C:\\u"}},
    )
    assert user_registry.main(["--repo-root", str(root)]) == 0
    assert _user(_printed(capsys))["name"] == "tester"


def test_the_environment_supplies_the_checkout_when_the_argument_is_absent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Without ``--repo-root`` the checkout is ``NUCLEUS_REPO_ROOT``."""
    root = _checkout(
        tmp_path,
        defaults={},
        user="tester",
        profile={"homeDirectory": {"Windows": "C:\\u"}},
    )
    monkeypatch.setenv("NUCLEUS_REPO_ROOT", str(root))
    assert user_registry.main([]) == 0
    assert _user(_printed(capsys))["name"] == "tester"


def test_a_missing_repo_root_value_is_refused(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """``--repo-root`` without a value is a caller mistake, not a default."""
    assert user_registry.main(["--repo-root"]) == 1
    assert "--repo-root requires a value" in capsys.readouterr().err


def test_a_missing_users_root_keeps_the_original_text(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A checkout with no ``src/users`` reports the root it looked in."""
    assert user_registry.main(["--repo-root", str(tmp_path)]) == 1
    message = capsys.readouterr().err
    assert f"User registry root not found: {tmp_path / 'src' / 'users'}" in message


def test_a_user_without_a_home_directory_keeps_the_original_text(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A user whose ``homeDirectory`` does not resolve is refused by name."""
    root = _checkout(tmp_path, defaults={}, user="tester", profile={})
    assert user_registry.main(["--repo-root", str(root)]) == 1
    message = capsys.readouterr().err
    assert "User 'tester' missing required 'homeDirectory'" in message


def test_an_empty_registry_keeps_the_original_text(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A registry with no user directory at all is refused."""
    root = tmp_path / "repo"
    (root / "src" / "users" / "default").mkdir(parents=True)
    assert user_registry.main(["--repo-root", str(root)]) == 1
    assert "User registry contains no users" in capsys.readouterr().err
