"""The section registry: printed order, canonical tokens, and parent/child selection."""

import json
from pathlib import Path
from typing import cast

import pytest

from nucleus import Invocation
from nucleus_update import cli, sections

"""Public API of this conftest module (empty)."""
__all__ = ()

"""The repository root of this checkout."""
_REPO_ROOT = Path(__file__).resolve().parents[3]

"""The pinned lockfile whose top-level keys are updatable sections."""
_LOCKFILE = _REPO_ROOT / "src" / "lockfiles" / "lockfile.json"

"""The top-level lockfile keys that name no updatable section.

``updated`` and ``version`` are this tool's own bookkeeping, and ``suggestions``
reaches package registries from another source, so none of them dispatches.
"""
_NOT_SECTIONS = frozenset({"suggestions", "updated", "version"})


def test_listed_sections_keep_the_declared_order() -> None:
    """``--list-sections`` prints the registry literal in its declared order."""
    assert sections.VALID_SECTIONS[:3] == ("bun", "cargo-binstall", "cursor")
    assert sections.VALID_SECTIONS[-1] == "suggestions.vm-setup.windows"
    assert "vm-setup.nixos-iso" in sections.VALID_SECTIONS


def test_canonical_tokens_normalize_in_place() -> None:
    """A selection names registered sections and keeps their written order."""
    assert sections.normalize(
        " cargo-binstall , vm-setup.nixos-iso , vm-setup.tart-images "
    ) == ("cargo-binstall", "vm-setup.nixos-iso", "vm-setup.tart-images")


def test_empty_tokens_are_dropped() -> None:
    """A trailing or doubled comma names no section."""
    assert sections.normalize("bun,,") == ("bun",)
    assert sections.normalize("") == ()


def test_unknown_token_names_the_registry() -> None:
    """A misspelled token fails with a message naming the registry."""
    with pytest.raises(sections.UnknownSectionError) as raised:
        sections.normalize("nope")
    assert "unknown section 'nope'" in str(raised.value)
    assert "valid: bun,cargo-binstall,cursor" in str(raised.value)


def test_empty_selection_enables_everything() -> None:
    """No filter means every section runs."""
    assert sections.section_enabled((), "winget")
    assert sections.suggestions_enabled((), "suggestions.ollama")


def test_parent_selects_children_and_child_selects_parent() -> None:
    """A parent token enables its children, and a child token enables its parent."""
    assert sections.section_enabled(("vm-setup",), "vm-setup.nixos-iso")
    assert sections.section_enabled(("vm-setup.nixos-iso",), "vm-setup")
    assert not sections.section_enabled(("vm-setup.nixos-iso",), "winget")


def test_child_does_not_select_its_sibling() -> None:
    """Only a token naming the parent enables a sibling."""
    assert not sections.section_enabled(("vm-setup.nixos-iso",), "vm-setup.tart-images")


def test_suggestions_ignore_tokens_outside_their_subtree() -> None:
    """A non-suggestion token never enables a suggestion section."""
    assert not sections.suggestions_enabled(("bun",), "suggestions.ollama")
    assert sections.suggestions_enabled(("suggestions",), "suggestions.ollama")
    assert sections.suggestions_enabled(
        ("suggestions.cursor",), "suggestions.cursor.extra"
    )


def test_every_pinned_lockfile_section_is_updatable() -> None:
    """A section the lockfile pins but the registry omits can never refresh.

    That is how the ``pi`` pins drifted: the section existed and the list did
    not, so no query reached it.
    """
    document = cast(
        "dict[str, object]",
        json.loads(_LOCKFILE.read_text(encoding="utf-8")),
    )
    pinned = [
        key for key in document if not key.startswith("$") and key not in _NOT_SECTIONS
    ]

    assert {"bun", "pi"} <= set(pinned)
    assert [key for key in pinned if key not in sections.VALID_SECTIONS] == []


def test_explicit_update_subcommand_accepts_list_sections(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The explicit default subcommand advertises and handles --list-sections."""
    assert (
        cli.main(Invocation("update", ("update", "--list-sections"), frozenset(), {}))
        == 0
    )
    captured = capsys.readouterr()
    assert captured.err == ""
    assert captured.out.splitlines() == list(sections.VALID_SECTIONS)
    assert cli.main(Invocation("update", ("update", "--help"), frozenset(), {})) == 0
    assert "--list-sections" in capsys.readouterr().out
