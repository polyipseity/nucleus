"""Behavioural tests for `nucleus.core.nixconf`: the one Nix config merger."""

import importlib.util
from pathlib import Path
from types import ModuleType

import pytest

from nucleus.core.nixconf import nix_config

"""Public API of this test module (empty)."""
__all__ = ()

"""Every inherited shape and the exact configuration it produces."""
_CASES: tuple[tuple[str | None, str], ...] = (
    (
        None,
        "experimental-features = dynamic-derivations flakes nix-command\nmin-free = 0",
    ),
    (
        "",
        "experimental-features = dynamic-derivations flakes nix-command\nmin-free = 0",
    ),
    (
        "   \n\t",
        "experimental-features = dynamic-derivations flakes nix-command\nmin-free = 0",
    ),
    (
        "max-jobs = 4",
        (
            "max-jobs = 4\n"
            "experimental-features = dynamic-derivations flakes nix-command\n"
            "min-free = 0"
        ),
    ),
    (
        "experimental-features = nix-command",
        (
            "experimental-features = nix-command dynamic-derivations flakes\n"
            "min-free = 0"
        ),
    ),
    (
        "min-free = 1000\nmax-free = 0",
        (
            "min-free = 1000\nmax-free = 0\n"
            "experimental-features = dynamic-derivations flakes nix-command"
        ),
    ),
    (
        "min-free = 1000\nexperimental-features = flakes",
        (
            "min-free = 1000\n"
            "experimental-features = flakes dynamic-derivations nix-command"
        ),
    ),
    (
        "access-tokens = github.com=token\nexperimental-features = nix-command flakes",
        (
            "access-tokens = github.com=token\n"
            "experimental-features = nix-command flakes dynamic-derivations\n"
            "min-free = 0"
        ),
    ),
)


def _load_hook() -> ModuleType:
    """Load ``scripts/prek_hooks.py`` by path, as the hook itself loads nixconf."""
    path = Path(__file__).resolve().parents[4] / "scripts" / "prek_hooks.py"
    spec = importlib.util.spec_from_file_location("prek_hooks_nixconf", path)
    if spec is None or spec.loader is None:
        raise ImportError(f"the hook script cannot be loaded: {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize(("inherited", "expected"), _CASES)
def test_nix_config_merges_into_what_it_inherits(
    inherited: str | None, expected: str
) -> None:
    """Inherited settings survive in order, missing settings are added once."""
    assert nix_config(inherited) == expected


@pytest.mark.parametrize(("inherited", "expected"), _CASES)
def test_the_hook_and_commands_share_one_implementation(
    inherited: str | None, expected: str
) -> None:
    """The hook and the commands produce the same config for every input."""
    hook = _load_hook()
    assert hook.nix_config(inherited) == nix_config(inherited) == expected
