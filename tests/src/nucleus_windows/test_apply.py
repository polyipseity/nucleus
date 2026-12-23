"""The Windows apply's command line, registry projection, and pinning names."""

from pathlib import Path

import pytest

from nucleus import Invocation
from nucleus.core import jsonio
from nucleus.core.jsonio import JSON
from nucleus_windows import apply as apply_module

"""Public API of this module."""
__all__: tuple[str, ...] = ()


def test_no_arguments_select_every_default():
    """An apply with no options converges the default DSC set for the session user."""
    options = apply_module._options(())
    assert options is not None
    assert options.users == ()
    assert options.config_files == apply_module._DEFAULT_CONFIG_FILES
    assert options.secrets
    assert options.user_state
    assert options.system


def test_a_repeated_user_and_config_file_are_all_kept():
    """Both value flags are repeatable, and the order given is the order kept."""
    options = apply_module._options(
        ("--user", "first", "--config-file", "system/env.dsc.yml", "--user", "second")
    )
    assert options is not None
    assert options.users == ("first", "second")
    assert options.config_files == ("system/env.dsc.yml",)


def test_optional_parity_turns_off_all_three_groups():
    """The umbrella switch clears secrets, user-state, and system together."""
    options = apply_module._options(("--no-optional-parity",))
    assert options is not None
    assert not options.secrets
    assert not options.user_state
    assert not options.system


def test_a_narrow_switch_leaves_the_other_groups_on():
    """Each group's own switch touches only that group."""
    options = apply_module._options(("--no-secrets-parity",))
    assert options is not None
    assert not options.secrets
    assert options.user_state
    assert options.system


def test_a_value_flag_without_a_value_is_refused():
    """A dangling flag is a usage error, not an empty username."""
    assert apply_module._options(("--user",)) is None


def test_an_unknown_argument_is_refused():
    """An argument this command does not own never reaches a step."""
    assert apply_module._options(("--mystery",)) is None


def test_a_usage_error_exits_two():
    """A refused command line reports the usage status, not a convergence one."""
    assert apply_module.main(Invocation("apply", ("--mystery",), frozenset(), {})) == 2


def _records(*bodies: dict[str, JSON]) -> dict[str, JSON]:
    """Return a registry document carrying ``bodies`` as its users."""
    return {
        "users": [body for body in bodies],
        "primaryUser": bodies[0] if bodies else None,
    }


def test_a_user_record_keeps_its_home_files_and_dev_repos():
    """Every field the apply reads is projected from the registry document."""
    records = apply_module._user_records(
        _records(
            {
                "name": "admin",
                "homeDirectory": "C:/Users/admin",
                "dscConfigFiles": ["env.dsc.yml"],
                "devRepos": {"enable": True, "repositories": [{"name": "x"}]},
            }
        )
    )
    assert records[0].name == "admin"
    assert records[0].home == Path("C:/Users/admin")
    assert records[0].dsc_config_files == ("env.dsc.yml",)
    assert records[0].dev_repos["enable"] is True


def test_a_user_record_without_a_home_is_refused():
    """A record with no profile directory would converge the wrong place."""
    with pytest.raises(apply_module._ApplyError, match="no home directory"):
        apply_module._user_records(_records({"name": "admin"}))


def test_a_document_without_a_users_list_is_refused():
    """An empty document is a broken registry, not an empty host."""
    with pytest.raises(apply_module._ApplyError, match="no users list"):
        apply_module._user_records({})


def test_a_user_with_no_declared_file_adds_nothing():
    """A user whose entry declares no DSC file leaves the host set alone."""
    records = apply_module._user_records(
        _records({"name": "admin", "homeDirectory": "C:/Users/admin"})
    )
    assert apply_module._config_files(records, ("admin",), ("system/env.dsc.yml",)) == (
        "system/env.dsc.yml",
    )


def test_a_per_user_file_is_named_under_the_user_directory_once():
    """Two records naming the same file add it once, under ``user/``."""
    records = apply_module._user_records(
        _records(
            {
                "name": "admin",
                "homeDirectory": "C:/Users/a",
                "dscConfigFiles": ["env.dsc.yml"],
            },
            {
                "name": "guest",
                "homeDirectory": "C:/Users/g",
                "dscConfigFiles": ["env.dsc.yml"],
            },
        )
    )
    files = apply_module._config_files(
        records, ("admin", "guest"), ("system/env.dsc.yml",)
    )
    assert files == ("system/env.dsc.yml", "user/env.dsc.yml")


def test_a_separator_or_dotdot_in_a_user_file_is_refused():
    """A registry entry may not name a file outside the user directory."""
    for name in ("../escape.dsc.yml", "sub/env.dsc.yml", "sub\\env.dsc.yml"):
        records = apply_module._user_records(
            _records(
                {
                    "name": "admin",
                    "homeDirectory": "C:/Users/a",
                    "dscConfigFiles": [name],
                }
            )
        )
        with pytest.raises(apply_module._ApplyError, match="path separators"):
            apply_module._config_files(records, ("admin",), ())


def test_an_unselected_user_contributes_no_file():
    """Only the users this run configures contribute their declared files."""
    records = apply_module._user_records(
        _records(
            {
                "name": "admin",
                "homeDirectory": "C:/Users/a",
                "dscConfigFiles": ["env.dsc.yml"],
            }
        )
    )
    assert apply_module._config_files(records, ("guest",), ()) == ()


def test_every_pinned_copy_lands_under_the_generated_directory():
    """The pinned names and the remapped names agree, so WinGet finds each file."""
    paths = apply_module._Paths(
        repo_root=Path("/repo"),
        config_dir=Path("/repo/src/nucleus_windows/host"),
        secrets_dir=Path("/repo/src/secrets"),
        machine_ssh_key=Path("/ProgramData/ssh/ssh_host_ed25519_key"),
        primary_ssh_key=Path(),
        sops="sops",
        gpg="gpg",
        ssh_keygen="ssh-keygen",
        prek="",
    )
    for name in (*apply_module._LOCKED_CONFIG_FILES, apply_module._PACKAGES_CONFIG):
        written = apply_module._locked_path(paths, name)
        applied = apply_module._remapped((name,))
        assert str(written) == str(paths.config_dir / applied[0])


def test_an_unpinned_document_keeps_its_name():
    """A DSC file the lockfile does not pin is applied where it lives."""
    assert apply_module._remapped(("system/env.dsc.yml",)) == ("system/env.dsc.yml",)


def test_the_package_registry_narrows_the_emitted_set(tmp_path):
    """The declared package ids reach WinGet as the ``--enabled-packages`` list."""
    declaration = tmp_path / apply_module._WINGET_PACKAGES
    declaration.parent.mkdir(parents=True)
    jsonio.write_atomic(declaration, {"packages": ["A.A", "B.B", "A.A"]})
    assert apply_module._enabled_packages(_paths_at(tmp_path)) == ("A.A", "B.B")


def test_an_absent_package_registry_keeps_every_package(tmp_path):
    """A missing declaration degrades to the full set instead of failing."""
    assert apply_module._enabled_packages(_paths_at(tmp_path)) == ()


def test_an_unreadable_package_registry_keeps_every_package(tmp_path):
    """A malformed declaration degrades the same way, and says so."""
    declaration = tmp_path / apply_module._WINGET_PACKAGES
    declaration.parent.mkdir(parents=True)
    declaration.write_text("{", encoding="utf-8")
    assert apply_module._enabled_packages(_paths_at(tmp_path)) == ()


def test_a_packages_document_without_a_list_keeps_every_package(tmp_path):
    """A document that parses but carries no array is still unreadable for this."""
    declaration = tmp_path / apply_module._WINGET_PACKAGES
    declaration.parent.mkdir(parents=True)
    jsonio.write_atomic(declaration, {"packages": "A.A"})
    assert apply_module._enabled_packages(_paths_at(tmp_path)) == ()


def test_the_failures_are_reported_not_swallowed(tmp_path, capsys):
    """A degraded package set is a warning line, never silence."""
    apply_module._enabled_packages(_paths_at(tmp_path))
    written = capsys.readouterr()
    assert "emitting all packages" in (written.out + written.err)


@pytest.mark.parametrize("value,expected", [(True, "true"), (False, "false")])
def test_parity_switches_reach_a_step_as_lowercase_booleans(value, expected):
    """Every step reads parity switches as lowercase boolean strings."""
    assert apply_module._enabled(value) == expected


def test_an_unset_environment_variable_is_refused(monkeypatch):
    """A step that needs a variable may not be handed an invented value."""
    monkeypatch.delenv("PROGRAMDATA", raising=False)
    with pytest.raises(apply_module._ApplyError, match="PROGRAMDATA is unset"):
        apply_module._environment("PROGRAMDATA")


def test_a_step_that_fails_stops_the_apply(monkeypatch):
    """A non-zero step is an error naming the step, never a warning."""
    monkeypatch.setattr(apply_module.service_entries, "run", lambda argv: 3)
    with pytest.raises(apply_module._ApplyError, match="caddy failed with status 3"):
        apply_module._service("caddy", "--enabled", "true")


def test_a_returning_step_does_not_stop_the_apply(monkeypatch):
    """A zero status is the only signal the apply needs to continue."""
    monkeypatch.setattr(apply_module.service_entries, "run", lambda argv: 0)
    apply_module._service("caddy", "--enabled", "true")


def test_the_pins_are_exactly_the_documents_the_lockfile_covers():
    """A new pinned document is one entry, not a second copy of the list."""
    assert set(apply_module._LOCKED_CONFIG_FILES) <= set(
        apply_module._DEFAULT_CONFIG_FILES
    )
    assert apply_module._PACKAGES_CONFIG in apply_module._DEFAULT_CONFIG_FILES
    assert apply_module._PACKAGES_CONFIG not in apply_module._LOCKED_CONFIG_FILES


def _paths_at(root: Path) -> apply_module._Paths:
    """Return the paths record rooted at ``root``, with no executables."""
    return apply_module._Paths(
        repo_root=root,
        config_dir=root / "config",
        secrets_dir=root / "secrets",
        machine_ssh_key=root / "ssh_host_ed25519_key",
        primary_ssh_key=Path(),
        sops="sops",
        gpg="gpg",
        ssh_keygen="ssh-keygen",
        prek="",
    )


def test_wallpapers_reports_a_malformed_decrypted_document(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A decrypted wallpaper with no string data becomes an _ApplyError."""
    user = tmp_path.name
    repo = tmp_path / "repo"
    overlay = repo / "src" / "users" / user / "wallpapers"
    (overlay / "encrypted").mkdir(parents=True)
    (overlay / "encrypted" / "a.png.sops").write_text("blob")
    (overlay / "wallpapers").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(apply_module.getpass, "getuser", lambda: user)
    monkeypatch.setattr(
        apply_module.service_entries,
        "decrypted",
        lambda *_args, **_kwargs: {"data": 1},
    )
    record = apply_module._User(name=user, home=tmp_path)
    with pytest.raises(apply_module._ApplyError, match="carries no data"):
        apply_module._wallpapers(_paths_at(repo), (record,))


def test_wallpapers_decrypts_through_the_shared_plaintext_helper(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The apply hands each blob to the shared plaintext helper."""
    user = tmp_path.name
    repo = tmp_path / "repo"
    overlay = repo / "src" / "users" / user / "wallpapers"
    (overlay / "encrypted").mkdir(parents=True)
    (overlay / "encrypted" / "a.png.sops").write_text("blob")
    (overlay / "wallpapers").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(apply_module.getpass, "getuser", lambda: user)
    seen: list[Path] = []

    def plaintext(blob: Path, *, decrypt: object) -> bytes:
        """Record the blob and answer bytes without running the chain."""
        del decrypt
        seen.append(blob)
        return b"pixels"

    monkeypatch.setattr(apply_module.wallpapers, "plaintext", plaintext)
    record = apply_module._User(name=user, home=tmp_path)
    deployed = apply_module._wallpapers(_paths_at(repo), (record,))
    assert deployed == str(tmp_path / "Pictures" / "wallpapers" / "a.png")
    assert seen == [overlay / "encrypted" / "a.png.sops"]
