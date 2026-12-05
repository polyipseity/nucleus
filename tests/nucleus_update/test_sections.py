"""The section registry: printed order, aliases, and parent/child selection."""

import pytest

from nucleus_update import sections

"""Public API of this conftest module (empty)."""
__all__ = ()


def test_listed_sections_keep_the_shell_order() -> None:
    """``--list-sections`` prints the registry literal in its declared order."""
    assert sections.VALID_SECTIONS[0] == "bun"
    assert sections.VALID_SECTIONS[-1] == "suggestions.vm-setup.windows"
    assert "vm-setup.nixos-iso" in sections.VALID_SECTIONS


def test_aliases_normalize_to_canonical_names() -> None:
    """The legacy bare names map to their dotted or hyphenated form."""
    assert sections.normalize("cargo") == ("cargo-binstall",)
    assert sections.normalize(" nixos-iso , tart-images ") == (
        "vm-setup.nixos-iso",
        "vm-setup.tart-images",
    )


def test_empty_tokens_are_dropped() -> None:
    """A trailing or doubled comma names no section."""
    assert sections.normalize("bun,,") == ("bun",)
    assert sections.normalize("") == ()


def test_unknown_token_names_the_registry() -> None:
    """A misspelled token fails with the shell's message."""
    with pytest.raises(sections.UnknownSectionError) as raised:
        sections.normalize("nope")
    assert "unknown section 'nope'" in str(raised.value)
    assert "valid: bun,cargo" in str(raised.value)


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
    """The shell enabled siblings only through a token that names the parent."""
    assert not sections.section_enabled(("vm-setup.nixos-iso",), "vm-setup.tart-images")


def test_suggestions_ignore_tokens_outside_their_subtree() -> None:
    """A non-suggestion token never enables a suggestion section."""
    assert not sections.suggestions_enabled(("bun",), "suggestions.ollama")
    assert sections.suggestions_enabled(("suggestions",), "suggestions.ollama")
    assert sections.suggestions_enabled(
        ("suggestions.cursor",), "suggestions.cursor.extra"
    )
