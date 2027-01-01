"""The identity of one nucleus step: a stable kebab id and a display name."""

import re
from dataclasses import dataclass

"""Public API of this module."""
__all__ = ("GIT_HOOKS", "SHELL", "Identity", "IdentityError", "validate_name")

"""The grammar of a step id: lower-case kebab words starting with a letter."""
_ID = re.compile(r"[a-z][a-z0-9]*(-[a-z0-9]+)*")

"""The grammar of one display-name word: a letter followed by letters, digits, or hyphens."""
_NAME_WORD = re.compile(r"[A-Za-z][A-Za-z0-9-]*")


class IdentityError(ValueError):
    """A step identity whose id or display name breaks the naming policy."""


@dataclass(frozen=True, slots=True)
class Identity:
    """One step's id for code and its display name for the console and log."""

    id: str
    name: str

    def __post_init__(self) -> None:
        """Refuse an id that is not kebab case and a name outside the display grammar."""
        if _ID.fullmatch(self.id) is None:
            raise IdentityError(f"step id {self.id!r} is not lower-case kebab case")
        validate_name(self.name)


def validate_name(name: str) -> None:
    """Refuse a display name outside the word grammar or written in Title Case."""
    words = name.split(" ")
    if any(_NAME_WORD.fullmatch(word) is None for word in words):
        raise IdentityError(
            f"display name {name!r} must be space-separated words of letters, "
            "digits, and hyphens"
        )
    if all(word[0].isupper() for word in words):
        raise IdentityError(
            f"display name {name!r} is Title Case, capitalise only proper nouns"
        )


"""The shell integration identity shared by the shell startup banner."""
SHELL = Identity("shell", "shell integration")

"""The git hook installation identity shared by the hook installers."""
GIT_HOOKS = Identity("git-hook-installation", "git hook installation")
