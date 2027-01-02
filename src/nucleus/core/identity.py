"""The identity of one nucleus step: a stable kebab id and a display name."""

import re
from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType

"""Public API of this module."""
__all__ = (
    "AI",
    "CADDY",
    "GC",
    "GIT_HOOKS",
    "SHELL",
    "SOPS",
    "SVC",
    "USER_JOBS",
    "VM",
    "Identity",
    "IdentityError",
    "validate_name",
)

"""The grammar of a step id: lower-case kebab words starting with a letter."""
_ID = re.compile(r"[a-z][a-z0-9]*(-[a-z0-9]+)*")

"""The grammar of one display-name word: a letter followed by letters, digits, or hyphens."""
_NAME_WORD = re.compile(r"[A-Za-z][A-Za-z0-9-]*")

"""The canonical spelling of every proper noun and acronym a display name may carry."""
_PROPER_NOUNS: Mapping[str, str] = MappingProxyType(
    {
        "ai": "AI",
        "caddy": "Caddy",
        "gc": "GC",
        "jellyfin": "Jellyfin",
        "json": "JSON",
        "macbook": "MacBook",
        "macos": "macOS",
        "nix": "Nix",
        "nixos": "NixOS",
        "powershell": "PowerShell",
        "pssa": "PSSA",
        "python": "Python",
        "scoop": "Scoop",
        "sops": "SOPS",
        "vm": "VM",
        "windows": "Windows",
        "yaml": "YAML",
    }
)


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


def _capitalised(word: str) -> bool:
    """Return whether any character of ``word`` is capitalised."""
    return any(character.isupper() for character in word)


def validate_name(name: str) -> None:
    """Refuse a display name outside the word grammar or outside natural sentence case.

    The name is space-separated words of letters, digits, and hyphens. Capitalise
    only proper nouns and acronyms, so a multi-word name where every word is
    capitalised is Title Case, a capitalised first word that is not a proper noun
    breaks the lower-case default, and a proper noun or acronym must carry its
    canonical spelling.
    """
    words = name.split(" ")
    if any(_NAME_WORD.fullmatch(word) is None for word in words):
        raise IdentityError(
            f"display name {name!r} must be space-separated words of letters, "
            "digits, and hyphens"
        )
    if len(words) > 1 and all(_capitalised(word) for word in words):
        raise IdentityError(
            f"display name {name!r} is Title Case, capitalise only proper nouns "
            "and acronyms"
        )
    first = words[0]
    if _capitalised(first) and first.split("-")[0].lower() not in _PROPER_NOUNS:
        raise IdentityError(
            f"display name {name!r} capitalises its first word {first!r}, but an "
            "ordinary first word stays lower-case"
        )
    for word in words:
        for part in word.split("-"):
            canonical = _PROPER_NOUNS.get(part.lower())
            if canonical is None and _capitalised(part):
                raise IdentityError(
                    f"display name {name!r} capitalises {part!r}, but only proper "
                    "nouns and acronyms are capitalised"
                )
            if canonical is not None and part != canonical:
                raise IdentityError(
                    f"display name {name!r} writes {part!r} where the canonical "
                    f"spelling is {canonical!r}"
                )


"""The shell integration identity shared by the shell startup banner."""
SHELL = Identity("shell", "shell integration")

"""The git hook installation identity shared by the hook installers."""
GIT_HOOKS = Identity("git-hook-installation", "git hook installation")

"""The post-activation user jobs identity shared by the runner and the apply command."""
USER_JOBS = Identity("post-activation-user-jobs", "post-activation user jobs")

"""The AI model sync identity shared by the AI and apply commands."""
AI = Identity("ai", "AI")

"""The Caddy local CA trust identity shared by the service and apply commands."""
CADDY = Identity("caddy", "Caddy")

"""The garbage collection identity shared by the GC and apply commands."""
GC = Identity("gc", "GC")

"""The SOPS decryption identity shared by the secret readers and the apply command."""
SOPS = Identity("sops", "SOPS")

"""The service integration identity shared by the service and apply commands."""
SVC = Identity("svc", "svc")

"""The VM management identity shared by the VM and apply commands."""
VM = Identity("vm", "VM")
