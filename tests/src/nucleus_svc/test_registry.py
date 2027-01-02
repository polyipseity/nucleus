"""The registry's own reads: the mounts a prefix-match entry expands to."""

import json
from collections.abc import Mapping, Sequence
from pathlib import Path

import pytest

from nucleus.core import jsonio, process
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
    monkeypatch.delenv("SUDO_UID", raising=False)
    monkeypatch.delenv("NUCLEUS_USERNAME", raising=False)
    monkeypatch.setattr(registry.context, "elevated", lambda: False)
    monkeypatch.setattr(registry.context, "uid", lambda: 501)
    monkeypatch.setattr(registry.context.getpass, "getuser", lambda: "tester")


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

    found = registry.configured_mounts("MacBook")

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

    found = registry.configured_mounts("Windows")

    assert found == ({"id": "One", "localPath": "clouds\\One", "enable": False},)


def test_an_unknown_invoking_user_contributes_no_mounts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A user the registry does not hold expands to nothing rather than failing."""
    _checkout(tmp_path, mounts=[{"id": "One", "localPath": "clouds/One"}])
    monkeypatch.setattr(registry.context, "repository_root", lambda: tmp_path)
    monkeypatch.setattr(registry.context.getpass, "getuser", lambda: "absent")

    assert registry.configured_mounts("MacBook") == ()


def test_a_checkout_without_users_is_a_registry_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A tree that cannot be assembled names the registry it could not read."""
    monkeypatch.setattr(registry.context, "repository_root", lambda: tmp_path)

    with pytest.raises(
        registry.console.SvcError, match="cannot read the user registry"
    ):
        registry.configured_mounts("MacBook")


def _services(root: Path, document: Mapping[str, object]) -> Path:
    """Write a checkout's service registry under ``root``."""
    target = root / "src" / "nucleus_svc" / "services.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        json.dumps({"$schema": "./services.schema.json", **document}), "utf-8"
    )
    return root


def _gate_registry() -> dict[str, object]:
    """Return one exact row, one prefix row, and one row this host omits."""
    return {
        "caddy": {
            "hosts": {
                "MacBook": {
                    "type": "macos-launchctl",
                    "service": "homebrew.mxcl.caddy",
                    "scope": "system",
                }
            }
        },
        "cloud-mount": {
            "hosts": {
                "MacBook": {
                    "type": "macos-launchctl",
                    "service": "local.cloud-mount.",
                    "scope": "system",
                    "prefixMatch": True,
                },
                "NixOS": {"type": "omitted"},
            }
        },
    }


def test_gate_targets_lists_exact_rows_and_live_prefix_instances(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The order follows the registry: an exact key, then one id per live instance."""
    _services(tmp_path, _gate_registry())
    monkeypatch.setattr(
        registry.supervisor,
        "live_instances",
        lambda entry, **kwargs: (
            ("local.cloud-mount.a", "local.cloud-mount.c")
            if entry.get("prefixMatch") is True
            else ()
        ),
    )
    assert registry.gate_targets(tmp_path, "MacBook") == (
        "caddy",
        "local.cloud-mount.a",
        "local.cloud-mount.c",
    )


def test_gate_targets_omits_a_prefix_row_with_no_live_instance(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A configured-only row contributes nothing: the key names no unit to enable."""
    _services(tmp_path, _gate_registry())
    monkeypatch.setattr(
        registry.supervisor, "live_instances", lambda entry, **kwargs: ()
    )
    assert registry.gate_targets(tmp_path, "MacBook") == ("caddy",)


def test_gate_targets_skips_a_host_the_row_omits(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A row another host owns is not a target here."""
    _services(tmp_path, _gate_registry())
    monkeypatch.setattr(
        registry.supervisor, "live_instances", lambda entry, **kwargs: ()
    )
    assert registry.gate_targets(tmp_path, "NixOS") == ()


def test_gate_targets_reads_the_given_checkout_not_the_recorded_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The apply clears gates for the tree it is about to build."""
    _services(tmp_path, _gate_registry())
    monkeypatch.setattr(
        registry.context,
        "services_json",
        lambda: tmp_path / "elsewhere" / "services.json",
    )
    monkeypatch.setattr(
        registry.supervisor, "live_instances", lambda entry, **kwargs: ()
    )
    assert registry.gate_targets(tmp_path, "MacBook") == ("caddy",)


def test_gate_targets_refuses_a_missing_registry(tmp_path: Path) -> None:
    """A registry the apply cannot read is an error, never an empty pass."""
    with pytest.raises(registry.console.SvcError):
        registry.gate_targets(tmp_path, "MacBook")


def test_a_metadata_only_registry_lists_nothing(tmp_path: Path) -> None:
    """`$schema` and `$logging` are not services, and reading them is not an error."""
    _services(tmp_path, {"$logging": {"MacBook": {"logDir": "~/logs"}}})
    assert registry.gate_targets(tmp_path, "MacBook") == ()


def test_gate_targets_refuses_an_unsupported_service_type(tmp_path: Path) -> None:
    """A type no host filter understands cannot be enabled, so it is refused."""
    _services(
        tmp_path,
        {"mystery": {"hosts": {"MacBook": {"type": "mystery-type"}}}},
    )
    with pytest.raises(registry.console.SvcError):
        registry.gate_targets(tmp_path, "MacBook")


def test_a_resolved_row_carries_the_service_firing_model(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The firing model lives on the service, so resolution keeps it on the row."""
    _services(
        tmp_path,
        {
            "sweep": {
                "firing": "timer",
                "hosts": {
                    "MacBook": {
                        "type": "macos-launchctl",
                        "service": "local.sweep",
                        "scope": "user",
                    }
                },
            },
            "server": {
                "hosts": {
                    "MacBook": {
                        "type": "macos-launchctl",
                        "service": "local.server",
                        "scope": "user",
                    }
                },
            },
        },
    )
    monkeypatch.setattr(registry.context, "repository_root", lambda: tmp_path)
    loaded = registry.Registry.load("MacBook", sudo_prefix=())

    rows = loaded.resolve(())

    assert {row.key: row.firing_kind for row in rows} == {
        "sweep": "timer",
        "server": "daemon",
    }


@pytest.mark.parametrize("firing", ("daemon", "timer"))
def test_firing_kind_accepts_the_schema_values(firing: str) -> None:
    """A declared firing value is the one the row carries."""
    assert registry.firing_kind({"firing": firing}) == firing


@pytest.mark.parametrize("firing", ("", "oneshot", 1))
def test_firing_kind_refuses_a_value_outside_the_schema(firing: jsonio.JSON) -> None:
    """A declared firing value outside the schema enum is an error, never a default."""
    with pytest.raises(registry.console.SvcError, match="firing"):
        registry.firing_kind({"firing": firing})


@pytest.mark.parametrize("value", ({}, {"firing": None}))
def test_firing_kind_defaults_only_a_row_that_declares_no_firing(
    value: Mapping[str, jsonio.JSON],
) -> None:
    """A row that declares no firing, or carries the filter's null, is a daemon."""
    assert registry.firing_kind(value) == "daemon"


def test_uses_system_launchd_refuses_a_row_without_scope() -> None:
    """A missing launchd scope is an error, never an implicit system row."""
    document: Mapping[str, jsonio.JSON] = {
        "row": {"hostEntry": {"type": "macos-launchctl", "service": "local.x"}}
    }
    loaded = registry.Registry(
        document=document, host="MacBook", mounts=(), sudo_prefix=()
    )

    with pytest.raises(registry.console.SvcError, match="declares scope"):
        registry.uses_system_launchd(loaded, ())


@pytest.mark.parametrize("scope", ("user", "system"))
def test_scope_of_entry_reads_the_declared_scope(scope: str) -> None:
    """A present scope resolves to its declared value."""
    assert registry.scope_of_entry({"scope": scope}) == scope


@pytest.mark.parametrize("entry", ({}, {"scope": None}, {"scope": "global"}))
def test_scope_of_entry_refuses_a_missing_or_unknown_scope(
    entry: Mapping[str, jsonio.JSON],
) -> None:
    """A missing or unknown scope is an error, never a silent default."""
    with pytest.raises(registry.console.SvcError, match="declares scope"):
        registry.scope_of_entry(entry)


@pytest.mark.parametrize(("scope", "expected"), (("user", False), ("system", True)))
def test_uses_system_launchd_reads_the_declared_scope(
    scope: str, expected: bool
) -> None:
    """A present scope keeps the previous launchd privilege decision."""
    document: Mapping[str, jsonio.JSON] = {
        "row": {
            "hostEntry": {
                "type": "macos-launchctl",
                "service": "local.x",
                "scope": scope,
            }
        }
    }
    loaded = registry.Registry(
        document=document, host="MacBook", mounts=(), sudo_prefix=()
    )

    assert registry.uses_system_launchd(loaded, ()) is expected


@pytest.mark.parametrize(
    ("svc_type", "accepted"),
    (
        ("macos-launchctl", True),
        ("nixos-systemctl", True),
        ("windows-native", True),
        ("windows-schtask", True),
        ("windows-user-autostart", True),
        ("not-a-service-type", False),
    ),
)
def test_the_host_filter_accepts_exactly_the_declared_types(
    tmp_path: Path, svc_type: str, accepted: bool
) -> None:
    """The one type gate the registry and the apply share."""
    _services(tmp_path, {"row": {"hosts": {"MacBook": {"type": svc_type}}}})
    if accepted:
        assert registry.gate_targets(tmp_path, "MacBook") == ("row",)
        return
    with pytest.raises(registry.console.SvcError):
        registry.gate_targets(tmp_path, "MacBook")


"""The three cloud-drive mounts a fixture user declares."""
_CLOUD_MOUNTS: list[object] = [
    {"id": "iCloud", "localPath": "clouds/iCloud", "remoteName": "iCloud"},
    {"id": "OneDrive", "localPath": "clouds/OneDrive", "remoteName": "OneDrive"},
    {
        "id": "GoogleDrive",
        "localPath": "clouds/GoogleDrive",
        "remoteName": "GoogleDrive",
    },
]


def _cloud_drive_registry() -> dict[str, object]:
    """Return one prefix-match cloud-drive row for the macOS host."""
    return {
        "cloud-drive": {
            "logging": {"dirs": {"user": ["cloud-drive"], "system": []}},
            "hosts": {
                "MacBook": {
                    "type": "macos-launchctl",
                    "service": "local.cloud-mount.",
                    "scope": "user",
                    "prefixMatch": True,
                }
            },
        }
    }


def test_a_prefix_entry_resolves_its_instances_without_sudo_variables(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The current uid alone expands the prefix when no sudo pair is set."""
    _checkout(tmp_path, mounts=_CLOUD_MOUNTS)
    _services(tmp_path, _cloud_drive_registry())
    monkeypatch.setattr(registry.context, "repository_root", lambda: tmp_path)
    monkeypatch.setattr(registry.supervisor, "live_instances", lambda *_a, **_k: ())
    loaded = registry.Registry.load("MacBook", sudo_prefix=())

    rows = loaded.resolve(("cloud-drive",))

    assert [row.instance for row in rows] == [
        "local.cloud-mount.iCloud",
        "local.cloud-mount.OneDrive",
        "local.cloud-mount.GoogleDrive",
    ]
    assert {row.row_class for row in rows} == {"configured"}


def test_an_elevated_prefix_entry_names_the_unresolved_invoking_user(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """An elevated run with no sudo pair reports it instead of probing root's domain."""
    _checkout(tmp_path, mounts=_CLOUD_MOUNTS)
    _services(tmp_path, _cloud_drive_registry())
    monkeypatch.setattr(registry.context, "repository_root", lambda: tmp_path)
    monkeypatch.setattr(registry.context, "elevated", lambda: True)
    calls: list[tuple[str, ...]] = []

    def record(argv: Sequence[str]) -> None:
        """Record one supervisor probe, which an unresolved run must not make."""
        calls.append(tuple(argv))
        raise AssertionError(f"no supervisor probe may run: {tuple(argv)}")

    monkeypatch.setattr(registry.supervisor.stream, "run", record)

    rows = registry.Registry.load("MacBook", sudo_prefix=()).resolve(("cloud-drive",))

    assert calls == []
    assert capsys.readouterr().err == (
        "svc: error: local.cloud-mount. — cannot resolve the invoking user while "
        "elevated, run as that user or with sudo so SUDO_USER and SUDO_UID are set\n"
    )
    assert [row.instance for row in rows] == ["cloud-drive"]
    assert rows[0].row_class == "pseudo"


def test_an_elevated_prefix_entry_uses_the_explicit_target_user(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """An elevated activation exports its target user, so mounts and probes resolve."""
    _checkout(tmp_path, mounts=_CLOUD_MOUNTS)
    _services(tmp_path, _cloud_drive_registry())
    monkeypatch.setattr(registry.context, "repository_root", lambda: tmp_path)
    monkeypatch.setattr(registry.context, "elevated", lambda: True)
    monkeypatch.setenv("NUCLEUS_USERNAME", "tester")
    monkeypatch.setattr(
        registry.context, "_named_uid", lambda name: 501 if name == "tester" else None
    )
    calls: list[tuple[str, ...]] = []

    def run(argv: Sequence[str], **_options: object) -> process.Completed:
        """Record the launchd listing probe and return one loaded mount."""
        calls.append(tuple(argv))
        return process.Completed(
            argv=tuple(argv),
            returncode=0,
            stdout="PID\tStatus\tLabel\n1\t0\tlocal.cloud-mount.iCloud\n",
            stderr="",
        )

    monkeypatch.setattr(registry.supervisor.stream, "run", run)

    rows = registry.Registry.load("MacBook", sudo_prefix=()).resolve(("cloud-drive",))

    assert calls == [("launchctl", "asuser", "501", "launchctl", "list")]
    assert [row.instance for row in rows] == [
        "local.cloud-mount.iCloud",
        "local.cloud-mount.OneDrive",
        "local.cloud-mount.GoogleDrive",
    ]
    assert {row.row_class for row in rows} == {"live", "configured"}
    assert capsys.readouterr().err == ""
