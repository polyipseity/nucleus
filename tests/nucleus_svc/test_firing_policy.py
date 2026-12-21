"""The service firing policy's claims, checked against the files it classifies.

The reference is the only place that says how a service fires, and every service
in the registry needs an answer there. It also names the scripts that own a
service's own work, so a path it names must still exist.
"""

import json
import re
from pathlib import Path
from typing import cast

"""Public API of this test module (empty)."""
__all__ = ()

"""The repository root of this checkout."""
_REPO_ROOT = Path(__file__).resolve().parents[2]

"""The registry every service in the tree is declared in."""
_REGISTRY = _REPO_ROOT / "src" / "nucleus_svc" / "services.json"

"""The reference that classifies each registry service."""
_POLICY = (
    _REPO_ROOT
    / ".agents"
    / "skills"
    / "nucleus-service"
    / "references"
    / "service-firing-policy.md"
)

"""A backticked repository-relative path the reference names."""
_PATH = re.compile(r"`((?:src|scripts)/[^`*\s]+)`")


def _policy() -> str:
    """Return the firing policy reference's text."""
    return _POLICY.read_text(encoding="utf-8")


def _services() -> tuple[str, ...]:
    """Return every service id the registry declares."""
    document = json.loads(_REGISTRY.read_text(encoding="utf-8"))
    return tuple(name for name in cast("dict[str, object]", document) if name[0] != "$")


def test_every_registry_service_is_classified() -> None:
    """A service with no row in the reference has an undocumented firing policy.

    The reference states that every service not in the oneshot list is a
    persistent daemon, so silence is a claim. It is the wrong claim when the
    service is a timer or a login one-shot, and it is unverifiable either way.
    """
    policy = _policy()

    missing = [name for name in _services() if f"`{name}`" not in policy]

    assert missing == []


def test_every_path_the_reference_names_exists() -> None:
    """A reference that names a deleted script sends the reader to nothing."""
    policy = _policy()

    named = sorted({match for match in _PATH.findall(policy) if "*" not in match})
    missing = [path for path in named if not (_REPO_ROOT / path).exists()]

    assert named
    assert missing == []
