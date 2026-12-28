"""Hermes: the registry, the blacklist, the suppression list, and the dotenv."""

from pathlib import Path

import pytest

from nucleus_windows import hermes_config, service_entries

"""Public API of this module."""
__all__: tuple[str, ...] = ()


def _registry(**overrides):
    """Return a registry document with the fields under test."""
    document = {
        "links": [{"name": "alpha", "source": "src/users/default/alpha"}],
        "blacklist": {"names": ["bad"], "categories": ["group"]},
    }
    document.update(overrides)
    return document


def test_a_registry_yields_its_links_and_blacklists():
    """The names and categories are separate sets."""
    links, names, categories = hermes_config.registry(_registry())
    assert links == (hermes_config.Skill("alpha", "src/users/default/alpha"),)
    assert names == {"bad"}
    assert categories == {"group"}


def test_a_registry_without_links_is_an_error():
    """A partial registry would silently unmanage every skill."""
    with pytest.raises(hermes_config.HermesError, match="no links"):
        hermes_config.registry({"blacklist": {"names": [], "categories": []}})


def test_a_registry_without_a_blacklist_is_an_error():
    """The blacklist is not optional either."""
    with pytest.raises(hermes_config.HermesError, match="no blacklist"):
        hermes_config.registry({"links": []})


def test_a_link_without_a_source_is_an_error():
    """A link with no source cannot be deployed."""
    with pytest.raises(hermes_config.HermesError, match="no source"):
        hermes_config.registry(
            {"links": [{"name": "a"}], "blacklist": {"names": [], "categories": []}}
        )


def test_the_blacklist_uses_or_semantics():
    """Either a name match or a category match is enough."""
    names = frozenset({"bad"})
    categories = frozenset({"group"})
    assert hermes_config.blacklisted("bad", "", names=names, categories=categories)
    assert hermes_config.blacklisted("ok", "group", names=names, categories=categories)
    assert not hermes_config.blacklisted(
        "ok", "fine", names=names, categories=categories
    )


def test_the_blacklist_is_case_sensitive():
    """A differently cased name is a different skill."""
    assert not hermes_config.blacklisted(
        "Bad", "", names=frozenset({"bad"}), categories=frozenset()
    )


def test_suppression_sorts_case_sensitively_and_deduplicates():
    """Differently cased names stay distinct, matching the POSIX sort."""
    assert hermes_config.suppress(("b", "A", "b")) == ("A", "b")


def test_suppression_keeps_the_existing_entries():
    """Adding a name never drops the ones already recorded."""
    assert hermes_config.suppress(("c",), existing=("a", "b")) == ("a", "b", "c")


def test_suppression_ignores_comments_and_blank_lines():
    """The marker file may carry comments, which are not names."""
    assert hermes_config.suppress((), existing=("# why", "", "a")) == ("a",)


def test_only_the_hermes_agent_user_secrets_are_selected():
    """Consumer and SOPS source both have to match."""
    document = {
        "secrets": [
            {
                "name": "a",
                "envVar": "A",
                "consumers": ["hermes-agent"],
                "sopsSource": "user",
            },
            {
                "name": "b",
                "envVar": "B",
                "consumers": ["litellm"],
                "sopsSource": "user",
            },
            {
                "name": "c",
                "envVar": "C",
                "consumers": ["hermes-agent"],
                "sopsSource": "system",
            },
        ]
    }
    assert hermes_config.secrets(document) == (hermes_config.Secret("a", "A"),)


def test_a_catalog_without_secrets_is_an_error():
    """A catalog that declares nothing would silently write an empty .env."""
    with pytest.raises(hermes_config.HermesError, match="no secrets"):
        hermes_config.secrets({})


def test_the_dotenv_renders_one_line_per_secret():
    """Each secret becomes its declared variable."""
    declared = (hermes_config.Secret("a", "A"), hermes_config.Secret("b", "B"))
    assert hermes_config.env_text(declared, {"a": "1", "b": "2"}) == "A=1\nB=2"


def test_a_missing_value_is_an_error():
    """Writing an empty variable would silently break the gateway."""
    with pytest.raises(hermes_config.HermesError, match="missing a"):
        hermes_config.env_text((hermes_config.Secret("a", "A"),), {})


def test_a_disabled_converge_removes_the_plugin_and_autostart(tmp_path):
    """Disable clears every carrier, including a stale Run value."""
    calls: list[tuple[str, object]] = []

    def record(kind, value=None):
        """Record one effect and answer nothing."""
        calls.append((kind, value))

    effects = hermes_config._Effects(
        decrypt_user_secrets=lambda root, user: {},
        directory_link=lambda name, source, link: None,
        find_application=lambda name: None,
        remove_blacklisted=lambda path: None,
        remove_protected=lambda name, path: record("unlink", path),
        remove_run_value=lambda name: record("run", name),
        remove_service=lambda name: record("service", name),
        remove_startup_items=lambda pattern: None,
        remove_task=lambda name: None,
        run=lambda argv: hermes_config._Result(ok=True, returncode=0, output=""),
        set_env=lambda name, value: None,
        set_protection=lambda name, path: None,
        set_run_value=lambda name, command: None,
        symlinks_allowed=lambda: True,
        write_secret=lambda path, text: None,
    )
    hermes_config.converge(tmp_path, tmp_path, "u", enabled=False, effects=effects)
    assert ("run", "nucleus-hermes-gateway") in calls
    assert ("service", "hermes-gateway") in calls


def test_a_config_link_refuses_to_replace_a_real_file(tmp_path):
    """A real config.yaml with operator edits must stop the apply."""
    target = tmp_path / "config.yaml"
    target.write_text("operator edits")
    with pytest.raises(hermes_config.HermesError, match="not a symlink"):
        hermes_config._config_link(
            "n", "u", Path("config.yml"), target, tmp_path, _null_effects()
        )


def test_a_real_skills_directory_is_refused(tmp_path):
    """A file where a skills directory belongs stops the apply."""
    path = tmp_path / "skills"
    path.write_text("x")
    with pytest.raises(hermes_config.HermesError, match="refusing to replace"):
        hermes_config._ensure_skills_directory(path, _null_effects())


def test_a_symlinked_skills_directory_is_replaced(tmp_path):
    """A writable profile directory replaces an older managed link."""
    real = tmp_path / "real"
    real.mkdir()
    path = tmp_path / "skills"
    path.symlink_to(real)
    removed: list[Path] = []

    def unlink(name, path):
        """Record the removal and perform it."""
        removed.append(path)
        path.unlink()

    effects = _null_effects(remove_protected=unlink)
    hermes_config._ensure_skills_directory(path, effects)
    assert removed == [path]
    assert path.is_dir() and not path.is_symlink()


def _null_effects(**overrides):
    """Return every effect as a no-op, with the given overrides."""
    base = {
        "decrypt_user_secrets": lambda root, user: {},
        "directory_link": lambda name, source, link: None,
        "find_application": lambda name: None,
        "remove_blacklisted": lambda path: None,
        "remove_protected": lambda name, path: None,
        "remove_run_value": lambda name: None,
        "remove_service": lambda name: None,
        "remove_startup_items": lambda pattern: None,
        "remove_task": lambda name: None,
        "run": lambda argv: hermes_config._Result(ok=True, returncode=0, output=""),
        "set_env": lambda name, value: None,
        "set_protection": lambda name, path: None,
        "set_run_value": lambda name, command: None,
        "symlinks_allowed": lambda: True,
        "write_secret": lambda path, text: None,
    }
    base.update(overrides)
    return hermes_config._Effects(**base)


def test_hermes_config_main_reports_a_malformed_user_record(tmp_path, capsys):
    """A registry record without its home directory fails as exit 1."""
    repo = tmp_path / "repo"
    user = repo / "src" / "users" / "u"
    user.mkdir(parents=True)
    (user / "profile.json").write_text('{"isPrimary": true}')
    assert (
        service_entries.hermes_config_main(
            [
                "--enabled",
                "true",
                "--gpg-exe",
                "gpg",
                "--host-key-path",
                str(tmp_path / "machine-key"),
                "--primary-ssh-key-path",
                "",
                "--repo-root",
                str(repo),
                "--sops-exe",
                "sops",
                "--user",
                "u",
            ]
        )
        == 1
    )
    assert "homeDirectory" in capsys.readouterr().err


def test_the_symlink_probe_keeps_the_combined_approved_snippet() -> None:
    """The combined Developer Mode/Administrator probe stays one PowerShell call."""
    source = (
        Path(__file__).resolve().parents[3]
        / "src"
        / "nucleus_windows"
        / "hermes_config.py"
    ).read_text(encoding="utf-8")
    assert "WindowsBuiltInRole]::Administrator" in source
    assert "AllowDevelopmentWithoutDevLicense" in source
    assert "IsUserAnAdmin" not in source
