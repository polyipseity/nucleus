"""Tests for the gc flag parser and the retention values it resolves."""

import pytest

from nucleus.core import cli as core_cli
from nucleus_gc import options

"""Public API of this test module (empty)."""
__all__ = ()

"""Every boolean flag, the field it writes, and the value it sets."""
BOOLEAN_FLAGS = (
    ("--tool-cache-gc", "tool_cache_gc", True),
    ("--no-tool-cache-gc", "tool_cache_gc", False),
    ("--git-cache-gc", "git_cache_gc", True),
    ("--no-git-cache-gc", "git_cache_gc", False),
    ("--hm-gc", "hm_gc", True),
    ("--no-hm-gc", "hm_gc", False),
    ("--system-gc", "system_gc", True),
    ("--no-system-gc", "system_gc", False),
    ("--nix-artifacts-gc", "nix_artifacts_gc", True),
    ("--no-nix-artifacts-gc", "nix_artifacts_gc", False),
    ("--nix-gc", "nix_gc", True),
    ("--no-nix-gc", "nix_gc", False),
    ("--duperemove-gc", "duperemove_gc", True),
    ("--no-duperemove-gc", "duperemove_gc", False),
    ("--ollama-gc", "ollama_gc", True),
    ("--no-ollama-gc", "ollama_gc", False),
    ("--sccache-gc", "sccache_gc", True),
    ("--no-sccache-gc", "sccache_gc", False),
    ("--wallpaper-gc", "wallpaper_gc", True),
    ("--no-wallpaper-gc", "wallpaper_gc", False),
    ("--vm-gc", "vm_gc", True),
    ("--no-vm-gc", "vm_gc", False),
    ("--vm-data-gc", "vm_data_gc", True),
    ("--no-vm-data-gc", "vm_data_gc", False),
    ("--log-gc", "log_gc", True),
    ("--no-log-gc", "log_gc", False),
    ("--journald-gc", "journald_gc", True),
    ("--no-journald-gc", "journald_gc", False),
    ("--scoop-gc", "scoop_gc", True),
    ("--no-scoop-gc", "scoop_gc", False),
    ("--dry-run", "dry_run", True),
    ("--no-dry-run", "dry_run", False),
)

"""Every value-taking flag and the field that carries its value."""
VALUE_FLAGS = (
    ("--expiry", "expiry"),
    ("--generations-keep", "generations_keep"),
    ("--hm-expiry", "hm_expiry"),
    ("--hm-generations-keep", "hm_generations_keep"),
    ("--log-compress", "log_compress"),
    ("--log-max-files", "log_max_files"),
    ("--log-max-size", "log_max_size"),
    ("--nix-expiry", "nix_expiry"),
    ("--system-generations-keep", "system_generations_keep"),
)


@pytest.mark.parametrize(("token", "attribute", "expected"), BOOLEAN_FLAGS)
def test_boolean_flag_sets_its_field(
    token: str, attribute: str, expected: bool
) -> None:
    """Each boolean flag writes its own field, positive or negative."""
    parsed = options.parse((token,))
    assert getattr(parsed, attribute) is expected


@pytest.mark.parametrize(("token", "attribute"), VALUE_FLAGS)
def test_value_flag_carries_its_value(token: str, attribute: str) -> None:
    """Each value flag takes the next argument as its value."""
    value = "true" if attribute == "log_compress" else "17"
    assert getattr(options.parse((token, value)), attribute) == value


def test_last_flag_wins() -> None:
    """A repeated flag keeps the value the last one set."""
    assert options.parse(("--no-nix-gc", "--nix-gc")).nix_gc is True
    assert options.parse(("--expiry", "1d", "--expiry", "2d")).expiry == "2d"


@pytest.mark.parametrize("token", ("-h", "--help"))
def test_help_flag(token: str) -> None:
    """Both help spellings set the help field."""
    assert options.parse((token,)).help is True


def test_parse_defaults() -> None:
    """An empty argument list returns every default."""
    parsed = options.parse(())
    assert parsed.dry_run is False
    assert parsed.vm_data_gc is False
    assert parsed.git_cache_gc is True
    assert parsed.scoop_gc is True


@pytest.mark.parametrize(
    ("value", "expected"), (("true", True), ("false", False), ("", False))
)
def test_git_cache_default_honours_the_variable(
    monkeypatch: pytest.MonkeyPatch, value: str, expected: bool
) -> None:
    """``NUCLEUS_GC_GIT_CACHE_GC`` only enables the step when it says ``true``."""
    monkeypatch.setenv("NUCLEUS_GC_GIT_CACHE_GC", value)
    assert options.parse(()).git_cache_gc is expected


def test_unsupported_argument_is_an_error() -> None:
    """An unknown token reports one shared usage error with the usage line."""
    with pytest.raises(core_cli.UsageError) as raised:
        options.parse(("--bogus",))
    assert raised.value.message == "unknown option '--bogus'"
    assert raised.value.usage == core_cli.render_usage(options.COMMAND_SPEC)


def test_value_flag_without_a_value_is_an_error() -> None:
    """A trailing value flag reports the missing argument instead of guessing."""
    with pytest.raises(core_cli.UsageError) as raised:
        options.parse(("--expiry",))
    assert raised.value.message == "--expiry needs a value"


def test_schedule_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    """Without a flag or environment override, ``7d`` and ``7`` apply to every scope."""
    monkeypatch.delenv("NUCLEUS_GC_EXPIRY", raising=False)
    monkeypatch.delenv("NUCLEUS_GC_GENERATIONS_KEEP", raising=False)
    monkeypatch.delenv("NUCLEUS_GC_HM_EXPIRY", raising=False)
    monkeypatch.delenv("NUCLEUS_GC_NIX_EXPIRY", raising=False)
    monkeypatch.delenv("NUCLEUS_GC_HM_GENERATIONS_KEEP", raising=False)
    monkeypatch.delenv("NUCLEUS_GC_SYSTEM_GENERATIONS_KEEP", raising=False)
    resolved = options.schedule(options.parse(()))
    assert resolved.system_expiry == "7d"
    assert resolved.nix_expiry == "7d"
    assert resolved.hm_expiry == "7d"
    assert resolved.system_generations_keep == "7"
    assert resolved.hm_generations_keep == "7"


def test_master_expiry_reaches_every_scope(monkeypatch: pytest.MonkeyPatch) -> None:
    """``--expiry`` is the master override for nix and Home Manager."""
    monkeypatch.delenv("NUCLEUS_GC_HM_EXPIRY", raising=False)
    monkeypatch.delenv("NUCLEUS_GC_NIX_EXPIRY", raising=False)
    resolved = options.schedule(options.parse(("--expiry", "14d")))
    assert (resolved.system_expiry, resolved.nix_expiry, resolved.hm_expiry) == (
        "14d",
        "14d",
        "14d",
    )


def test_per_scope_flag_beats_the_master_flag() -> None:
    """A per-scope flag wins over ``--expiry``."""
    parsed = options.parse(("--expiry", "14d", "--hm-expiry", "3d"))
    assert options.schedule(parsed).hm_expiry == "3d"


def test_per_scope_variable_beats_the_master_flag(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A per-scope variable wins over ``--expiry`` but loses to its own flag."""
    monkeypatch.setenv("NUCLEUS_GC_NIX_EXPIRY", "30d")
    assert options.schedule(options.parse(("--expiry", "14d"))).nix_expiry == "30d"
    assert (
        options.schedule(
            options.parse(("--expiry", "14d", "--nix-expiry", "9d"))
        ).nix_expiry
        == "9d"
    )


def test_generation_flags_cascade(monkeypatch: pytest.MonkeyPatch) -> None:
    """A per-scope count falls back to the master count, then the variable."""
    monkeypatch.delenv("NUCLEUS_GC_SYSTEM_GENERATIONS_KEEP", raising=False)
    monkeypatch.delenv("NUCLEUS_GC_HM_GENERATIONS_KEEP", raising=False)
    resolved = options.schedule(options.parse(("--generations-keep", "3")))
    assert (resolved.system_generations_keep, resolved.hm_generations_keep) == (
        "3",
        "3",
    )
    per_scope = options.schedule(
        options.parse(("--generations-keep", "3", "--system-generations-keep", "5"))
    )
    assert (per_scope.system_generations_keep, per_scope.hm_generations_keep) == (
        "5",
        "3",
    )
