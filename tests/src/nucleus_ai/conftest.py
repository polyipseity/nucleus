"""Fixtures that keep every AI test away from the host's manifests and Ollama.

``NUCLEUS_REPO_ROOT`` is redirected to a temporary checkout holding the three
documents the command reads, so no suite resolves the real checkout or a real
service. ``NUCLEUS_HOST`` names the profile every asserted document carries, so
the suite reads the same values on every machine.
"""

import json
from collections.abc import Callable
from pathlib import Path

import pytest

from nucleus import Invocation
from nucleus.core.jsonio import JSON
from nucleus_ai import cli
from tests.src.nucleus_ai.stub import MODELS, SERVICES

"""Public API of this test configuration module (empty)."""
__all__ = ()

"""The documents keyed by their path under the checkout root."""
_DOCUMENTS: dict[str, JSON] = {
    "src/nucleus_ai/configs/ollama/models.json": MODELS,
    "src/lockfiles/lockfile.json": {"version": 1},
    "src/nucleus_svc/services.json": SERVICES,
}


"""The host profile every document these tests assert carries."""
_HOST = "MacBook"


@pytest.fixture(autouse=True)
def _isolated_checkout(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """Point the command at a temporary checkout and clear every AI variable."""
    root = tmp_path / "repo"
    (root / "src").mkdir(parents=True)
    (root / "src" / "flake.nix").write_text("")
    for relative, document in _DOCUMENTS.items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(document, indent=2) + "\n", encoding="utf-8")
    monkeypatch.setenv("NUCLEUS_REPO_ROOT", str(root))
    # WHY the host: profile and host name every expected document here, so it is
    # an input of the suite rather than whichever machine runs it. The
    # derivation from the platform has its own test.
    monkeypatch.setenv("NUCLEUS_HOST", _HOST)
    for name in (
        "NUCLEUS_AI_SYNC_POLL",
        "NUCLEUS_AI_SYNC_PROFILE",
        "NUCLEUS_AI_SYNC_TIMEOUT",
        "NUCLEUS_OLLAMA_HOST",
    ):
        monkeypatch.delenv(name, raising=False)
    return root


@pytest.fixture
def checkout(_isolated_checkout: Path) -> Path:
    """Return the temporary checkout root."""
    return _isolated_checkout


@pytest.fixture
def invoke() -> Callable[[list[str]], int]:
    """Return a runner that dispatches the AI command with the given arguments."""

    def run(arguments: list[str]) -> int:
        """Dispatch one AI invocation and return its exit code."""
        return cli.main(Invocation("ai", tuple(arguments), frozenset(), {}))

    return run
