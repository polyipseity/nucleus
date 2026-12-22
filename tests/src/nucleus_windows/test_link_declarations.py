"""Tests for the managed-link declarations."""

import pathlib

import pytest

from nucleus_windows import link_declarations

"""Public API of this module."""
__all__: tuple[str, ...] = ()


def _home() -> pathlib.Path:
    """Return a stand-in home directory."""
    return pathlib.Path("/home/poly")


def test_every_declaration_builds_links() -> None:
    """A label with no links would converge nothing and read as success."""
    for declaration in link_declarations.DECLARATIONS:
        assert declaration.paths(_home()), declaration.label


def test_the_opencode_config_bridges_to_the_shared_tree() -> None:
    """The two bridges name the shared agent tree, not a copy of it."""
    links = link_declarations.build("opencode-config", _home())
    sources = [link.source for link in links if link.source is not None]
    assert _home() / ".agents" / "agents" in sources
    assert _home() / ".agents" / "prompts" in sources


def test_the_opencode_config_links_its_overlay_file() -> None:
    """The config itself comes from the overlay, so a user override wins."""
    links = link_declarations.build("opencode-config", _home())
    overlay = [link for link in links if link.source is None]
    assert overlay == [
        link_declarations.Link(
            _home() / ".config" / "opencode" / "opencode.jsonc",
            "opencode",
            "opencode.jsonc",
        )
    ]


def test_the_pi_agent_links_keep_the_web_search_file_beside_the_agent_directory() -> (
    None
):
    """pi reads web-search.json one level above its agent directory."""
    destinations = [
        link.destination for link in link_declarations.build("pi-agent-config", _home())
    ]
    assert _home() / ".pi" / "web-search.json" in destinations
    assert _home() / ".pi" / "agent" / "settings.json" in destinations


def test_an_unknown_label_is_an_error() -> None:
    """A mistyped label must not converge nothing and report success."""
    with pytest.raises(KeyError, match="no link declaration is labelled"):
        link_declarations.build("nope", _home())
