"""The managed-link declarations, one table per shared agent tree.

Each script that deploys a set of links ends up asking the same question, so its
declaration lives here and :func:`nucleus_windows.managed_links.converge_links`
answers it. The per-user overlay supplies the repository-owned sources; the
shared ``~/.agents`` tree supplies the bridges that no overlay owns.
"""

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from nucleus_windows.managed_links import Link, direct

"""Public API of this module."""
__all__ = ("DECLARATIONS", "Declaration", "build")


@dataclass(frozen=True, slots=True)
class Declaration:
    """One script's set of links."""

    label: str
    """The command name every reported line carries."""

    paths: Callable[[Path], tuple[Link, ...]]
    """The links this declaration converges, given the user's home."""


def _opencode(home: Path) -> tuple[Link, ...]:
    """Return the opencode config link and its two agent bridges."""
    directory = home / ".config" / "opencode"
    return (
        Link(directory / "opencode.jsonc", "opencode", "opencode.jsonc"),
        direct(directory / "agents", home / ".agents" / "agents"),
        direct(directory / "commands", home / ".agents" / "prompts"),
    )


def _pi_agent(home: Path) -> tuple[Link, ...]:
    """Return the pi extension directory and its two config files."""
    return (
        Link(home / ".pi" / "agent" / "extensions", "pi", "extensions"),
        Link(home / ".pi" / "agent" / "settings.json", "pi", "settings.json"),
        Link(home / ".pi" / "web-search.json", "pi", "web-search.json"),
    )


def _cursor(home: Path) -> tuple[Link, ...]:
    """Return the Cursor config links onto the shared agent tree."""
    directory = home / ".cursor"
    return (
        direct(directory / "agents", home / ".agents" / "agents"),
        direct(directory / "commands", home / ".agents" / "prompts"),
        direct(directory / "rules", home / ".agents" / "instructions"),
    )


def _agents(home: Path) -> tuple[Link, ...]:
    """Return the shared agent tree links, which the other declarations bridge to."""
    return (
        Link(home / ".agents" / "agents", "agents", "agents"),
        Link(home / ".agents" / "prompts", "agents", "prompts"),
        Link(home / ".agents" / "instructions", "agents", "instructions"),
        Link(home / ".agents" / "skills", "agents", "skills"),
    )


def _hermes_plugin(home: Path) -> tuple[Link, ...]:
    """Return the harness-bridge plugin link into the Hermes home."""
    return (
        Link(
            home / ".hermes" / "plugins" / "harness-bridge",
            "hermes",
            "plugins/harness-bridge",
        ),
    )


"""Every declaration, keyed by the label its script used."""
DECLARATIONS: tuple[Declaration, ...] = (
    Declaration(label="agents-config", paths=_agents),
    Declaration(label="cursor-config", paths=_cursor),
    Declaration(label="hermes-config", paths=_hermes_plugin),
    Declaration(label="opencode-config", paths=_opencode),
    Declaration(label="pi-agent-config", paths=_pi_agent),
)


def build(label: str, home: Path) -> tuple[Link, ...]:
    """Return the links the declaration called ``label`` converges.

    Raises:
        KeyError: When no declaration carries that label, so a mistyped label
            never converges nothing.
    """
    for declaration in DECLARATIONS:
        if declaration.label == label:
            return declaration.paths(home)
    raise KeyError(f"no link declaration is labelled {label}")
