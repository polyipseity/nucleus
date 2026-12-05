"""The lockfile section registry ``update lockfile`` accepts and dispatches on.

The registry is one literal, as it was in the shell: ``--list-sections`` prints
it, ``--sections`` validates against it, and the pipeline asks it which sections
a selection enables. The legacy bare names and the ``cargo`` alias normalize to
their canonical dotted form before validation, and a section with no updater
stays manual with a warning instead of being skipped silently.
"""

from collections.abc import Mapping

"""Public API of this module."""
__all__ = (
    "ALIASES",
    "MANUAL_SECTIONS",
    "VALID_SECTIONS",
    "VALID_SECTIONS_CSV",
    "normalize",
    "section_enabled",
    "suggestions_enabled",
)

"""Every section name, in the order ``--list-sections`` prints it."""
VALID_SECTIONS_CSV = (
    "bun,cargo,cargo-binstall,cursor,deepfilternet,nix-index-database,nltk,pi,"
    "psgallery,qmd,rustup,scoop,source-builds,uv,version,vm-setup,"
    "vm-setup.nixos-iso,vm-setup.tart-images,vscode,whisper,winget,"
    "suggestions.cursor,suggestions.homebrew,suggestions.homebrew.masApps,"
    "suggestions.ollama,suggestions.opencode,suggestions.vscode,"
    "suggestions.vm-setup.windows"
)

"""Every section name, split from the registry literal."""
VALID_SECTIONS: tuple[str, ...] = tuple(VALID_SECTIONS_CSV.split(","))

"""The legacy spellings ``--sections`` still accepts, mapped to their canonical name."""
ALIASES: Mapping[str, str] = {
    "cargo": "cargo-binstall",
    "nixos-iso": "vm-setup.nixos-iso",
    "tart-images": "vm-setup.tart-images",
}

"""The valid sections whose pins no query can refresh, so they stay manual."""
MANUAL_SECTIONS: frozenset[str] = frozenset(
    {
        "cursor",
        "deepfilternet",
        "nltk",
        "qmd",
        "source-builds",
        "suggestions.homebrew.masApps",
        "suggestions.opencode",
        "suggestions.vm-setup.windows",
        "version",
        "vscode",
        "whisper",
    }
)


def normalize(selection: str) -> tuple[str, ...]:
    """Return the canonical section tokens of ``selection``, raising on an unknown one.

    Tokens are trimmed, empty tokens are dropped, and the legacy aliases map to
    their canonical name, exactly as the shell's normalization loop did.
    """
    if not selection:
        return ()
    tokens: list[str] = []
    for raw in selection.split(","):
        token = raw.strip()
        if not token:
            continue
        token = ALIASES.get(token, token)
        if token not in VALID_SECTIONS:
            raise UnknownSectionError(token)
        tokens.append(token)
    return tuple(tokens)


class UnknownSectionError(ValueError):
    """A ``--sections`` token that names no registered section."""

    def __init__(self, token: str) -> None:
        """Hold the rejected token and render the shell's message."""
        super().__init__(f"unknown section '{token}' (valid: {VALID_SECTIONS_CSV})")
        self.token = token


def section_enabled(selection: tuple[str, ...], name: str) -> bool:
    """Return whether ``selection`` enables ``name``, or every section when it is empty.

    A parent token enables its children, and a child token enables its parent,
    so ``vm-setup`` and ``vm-setup.nixos-iso`` select each other, as in the shell.
    """
    if not selection:
        return True
    return any(
        token == name or name.startswith(f"{token}.") or token.startswith(f"{name}.")
        for token in selection
    )


def suggestions_enabled(selection: tuple[str, ...], name: str) -> bool:
    """Return whether ``selection`` enables the suggestion section ``name``.

    Only tokens inside the ``suggestions`` subtree take part; an empty
    selection enables every suggestion, as the shell's helper did.
    """
    if not selection:
        return True
    for token in selection:
        if not token.startswith("suggestions"):
            continue
        if (
            token == "suggestions"
            or name.startswith(f"{token}.")
            or token.startswith(f"{name}.")
        ):
            return True
    return False
