"""The checkout, the host profile, and the environment knobs the command reads.

The shell entry point resolved all of these at the top of the file: the checkout
from ``derive_repo_root``, the profile from ``resolve_nucleus_host``, the Ollama
endpoint from ``services.json`` with an environment override, and the sync
timings from ``NUCLEUS_AI_SYNC_*``.
"""

import os
import sys
from dataclasses import dataclass
from pathlib import Path

from nucleus.core import repo
from nucleus_ai import console, document

"""Public API of this module."""
__all__ = (
    "DEFAULT_OLLAMA_HOST",
    "DEFAULT_SYNC_POLL",
    "DEFAULT_SYNC_TIMEOUT",
    "LOCKFILE",
    "MODELS_MANIFEST",
    "SERVICES",
    "Environment",
    "Paths",
    "environment",
    "paths",
)

"""The model catalog, relative to the checkout root."""
MODELS_MANIFEST = "src/modules/configs/ollama/models.json"

"""The lockfile, relative to the checkout root; its ``ollama`` rows pin digests."""
LOCKFILE = "src/lockfiles/lockfile.json"

"""The services registry, relative to the checkout root."""
SERVICES = "src/modules/services.json"

"""The endpoint the registry's default binding documents."""
DEFAULT_OLLAMA_HOST = "127.0.0.1:11434"

"""The readiness wait the shell defaulted to, in seconds."""
DEFAULT_SYNC_TIMEOUT = "60"

"""The readiness poll interval the shell defaulted to, in seconds."""
DEFAULT_SYNC_POLL = "2"


@dataclass(frozen=True, slots=True)
class Paths:
    """The checkout every document is read from, beside the resolved documents."""

    root: Path
    manifest: Path
    lockfile: Path
    services: Path


@dataclass(frozen=True, slots=True)
class Environment:
    """The resolved host, endpoint, and sync knobs one run reads."""

    host: str
    ollama_host: str
    timeout: int
    poll: int
    timeout_text: str
    poll_text: str
    sync_profile: str


def paths() -> Paths:
    """Return the checkout and its three documents.

    Raises:
        nucleus.core.repo.RepositoryError: The live checkout cannot be determined.
    """
    root = repo.repository_root()
    return Paths(
        root=root,
        manifest=root / MODELS_MANIFEST,
        lockfile=root / LOCKFILE,
        services=root / SERVICES,
    )


def environment(settings: Paths) -> Environment:
    """Return the environment knobs the shell read once at the top of the script."""
    timeout_text = os.environ.get("NUCLEUS_AI_SYNC_TIMEOUT", DEFAULT_SYNC_TIMEOUT)
    poll_text = os.environ.get("NUCLEUS_AI_SYNC_POLL", DEFAULT_SYNC_POLL)
    return Environment(
        host=_host(),
        ollama_host=_ollama_host(settings.services),
        timeout=_seconds(timeout_text, "NUCLEUS_AI_SYNC_TIMEOUT"),
        poll=_seconds(poll_text, "NUCLEUS_AI_SYNC_POLL"),
        timeout_text=timeout_text,
        poll_text=poll_text,
        sync_profile=os.environ.get("NUCLEUS_AI_SYNC_PROFILE", ""),
    )


def _host() -> str:
    """Return the profile host, as ``resolve_nucleus_host`` chose it."""
    override = os.environ.get("NUCLEUS_HOST")
    if override:
        return override
    match sys.platform:
        case "darwin":
            return "MacBook"
        case "linux":
            return "NixOS"
        case "win32":
            return "Windows"
        case _:
            return "Unknown"


def _ollama_host(services: Path) -> str:
    """Return the endpoint: the environment override, the registry binding, or the default."""
    override = os.environ.get("NUCLEUS_OLLAMA_HOST")
    if override:
        return override
    if not services.is_file():
        return DEFAULT_OLLAMA_HOST
    binding = document.read_services(services).default_binding("ollama")
    return binding if binding is not None else DEFAULT_OLLAMA_HOST


def _seconds(text: str, name: str) -> int:
    """Return ``text`` as a whole number of seconds, or raise naming ``name``."""
    try:
        value = int(text)
    except ValueError as failure:
        raise console.AiError(f"{name} is not an integer: {text}") from failure
    return value
