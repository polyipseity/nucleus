"""Resolve a ``flake.lock`` node into an install source and revision.

A tool declared with ``"pin": "flake:<node>"`` in
``src/modules/packages/desired.json`` must match the revision the declarative
POSIX provisioning uses, which no published release tracks. This turns the node
into the repository URL and revision both callers need, so the parsing lives in
exactly one place.

Failures are returned rather than raised, so each caller reports them in its own
voice: install-time hard error, or a drift report. The PowerShell predecessor
returned a hashtable ``@{Ok; Reason; Node}`` or ``@{Ok; Source; Rev}``; that
shape becomes a :data:`nucleus.core.result.Result` over two frozen dataclasses.
"""

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, cast

from nucleus.core import fs
from nucleus.core.result import Err, Ok, Result

"""Public API of this module."""
__all__ = ("Pin", "PinFailure", "PinReason", "resolve")

"""Why a node could not be resolved, spelled as the PowerShell module spelled it."""
type PinReason = Literal["missing-lockfile", "missing-node", "not-github"]

"""The JSON object type ``flake.lock`` parses into."""
type JSONObject = dict[str, object]


@dataclass(frozen=True, slots=True)
class Pin:
    """A usable pin: the GitHub repository URL and the locked revision."""

    source: str
    """``https://github.com/<owner>/<repo>``."""
    rev: str
    """The commit ``flake.lock`` recorded for the node."""


@dataclass(frozen=True, slots=True)
class PinFailure:
    """A node that carries no usable pin, with the reason code for it."""

    reason: PinReason
    """Why the node could not be resolved."""
    node: str
    """The node asked about, echoed so the caller can name it."""


def _object(value: object) -> JSONObject | None:
    """Return ``value`` as a JSON object, or ``None`` when it is another JSON shape."""
    return cast(JSONObject, value) if isinstance(value, dict) else None


def _node(locked_document: JSONObject, node: str) -> JSONObject | None:
    """Return the lock's entry for ``node``, or ``None`` when the lock does not name it."""
    nodes = _object(locked_document.get("nodes"))
    if nodes is None:
        return None
    return _object(nodes.get(node))


def _github_pin(node_entry: JSONObject) -> Pin | None:
    """Return the GitHub pin ``node_entry`` records, or ``None`` when it records none."""
    locked = _object(node_entry.get("locked"))
    if locked is None:
        return None
    rev = locked.get("rev")
    owner = locked.get("owner")
    repo = locked.get("repo")
    if (
        locked.get("type") != "github"
        or not isinstance(rev, str)
        or not rev
        or not isinstance(owner, str)
        or not owner
        or not isinstance(repo, str)
        or not repo
    ):
        return None
    return Pin(source=f"https://github.com/{owner}/{repo}", rev=rev)


def resolve(node: str, flake_lock_path: Path) -> Result[Pin, PinFailure]:
    """Resolve ``node`` from ``flake_lock_path``.

    A path that does not exist is ``missing-lockfile``; a lock without the node
    is ``missing-node``; a node whose ``locked`` record is absent, not ``github``,
    or lacking any of ``rev``/``owner``/``repo`` is ``not-github``. Malformed JSON
    raises, matching the PowerShell ``ConvertFrom-Json`` failure.
    """
    if not flake_lock_path.exists():
        return Err(PinFailure(reason="missing-lockfile", node=node))

    document = _object(json.loads(fs.read_text(flake_lock_path)))
    entry = _node(document, node) if document is not None else None
    if entry is None:
        return Err(PinFailure(reason="missing-node", node=node))

    pin = _github_pin(entry)
    if pin is None:
        return Err(PinFailure(reason="not-github", node=node))
    return Ok(pin)
