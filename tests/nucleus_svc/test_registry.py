"""The registry's own reads: the mounts a prefix-match entry expands to."""

import json
from pathlib import Path

import pytest

from nucleus_svc import registry

"""Public API of this test module (empty)."""
__all__: tuple[str, ...] = ()


def _checkout(root: Path, *, mounts: list[object]) -> Path:
    """Write a checkout whose one user declares ``mounts`` for every host."""
    users_root = root / "src" / "users"
    (users_root / "default").mkdir(parents=True)
    user = users_root / "tester"
    user.mkdir()
    (user / "cloud-drives.json").write_text(json.dumps({"mounts": mounts}), "utf-8")
    return root


@pytest.fixture(autouse=True)
def _invoking_user(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make the invoking user the fixture's own, so no real identity is read."""
    monkeypatch.delenv("SUDO_USER", raising=False)
    monkeypatch.setattr(registry.getpass, "getuser", lambda: "tester")


def test_the_configured_mounts_come_from_the_assembled_registry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Each mount arrives with its host-keyed fields already resolved."""
    _checkout(
        tmp_path,
        mounts=[
            {
                "id": "One",
                "localPath": {"MacBook": "clouds/One", "Windows": "clouds\\One"},
                "enable": {"MacBook": True, "Windows": False},
            }
        ],
    )
    monkeypatch.setattr(registry.context, "repository_root", lambda: tmp_path)

    found = registry._configured_mounts("MacBook")

    assert found == ({"id": "One", "localPath": "clouds/One", "enable": True},)


def test_a_different_host_resolves_the_same_mount_differently(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The host argument decides the values, not the calling machine."""
    _checkout(
        tmp_path,
        mounts=[
            {
                "id": "One",
                "localPath": {"MacBook": "clouds/One", "Windows": "clouds\\One"},
                "enable": {"MacBook": True, "Windows": False},
            }
        ],
    )
    monkeypatch.setattr(registry.context, "repository_root", lambda: tmp_path)

    found = registry._configured_mounts("Windows")

    assert found == ({"id": "One", "localPath": "clouds\\One", "enable": False},)


def test_an_unknown_invoking_user_contributes_no_mounts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A user the registry does not hold expands to nothing rather than failing."""
    _checkout(tmp_path, mounts=[{"id": "One", "localPath": "clouds/One"}])
    monkeypatch.setattr(registry.context, "repository_root", lambda: tmp_path)
    monkeypatch.setattr(registry.getpass, "getuser", lambda: "absent")

    assert registry._configured_mounts("MacBook") == ()


def test_a_checkout_without_users_is_a_registry_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A tree that cannot be assembled names the registry it could not read."""
    monkeypatch.setattr(registry.context, "repository_root", lambda: tmp_path)

    with pytest.raises(
        registry.console.SvcError, match="cannot read the user registry"
    ):
        registry._configured_mounts("MacBook")
