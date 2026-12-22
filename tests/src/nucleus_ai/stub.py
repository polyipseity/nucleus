"""The documents and the Ollama stand-in every AI test shares.

No test spawns ``ollama`` and none reaches the network: the command talks to the
client through :mod:`nucleus_ai.ollama`, and every one of those functions is
replaced here.
"""

import json
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

import pytest

from nucleus.core.jsonio import JSON
from nucleus_ai import context, ollama

"""Public API of this module."""
__all__ = ("MODELS", "SERVICES", "FakeOllama", "write_document")

"""The model catalog the isolated checkout holds."""
MODELS: JSON = {
    "models": {
        "MacBook": ["devstral-small-2:24b", "qwen2.5:1.5b"],
        "NixOS": ["qwen2.5:1.5b"],
        "Windows": ["qwen2.5:1.5b"],
    }
}

"""The services registry the isolated checkout holds."""
SERVICES: JSON = {
    "ollama": {
        "network": {
            "default": {
                "host": "127.0.0.1",
                "port": 11434,
                "protocol": "http",
                "health": {"path": "/api/version", "expect": {"status": 200}},
            }
        }
    },
    "litellm": {
        "network": {
            "default": {
                "host": "127.0.0.1",
                "port": 4000,
                "protocol": "http",
                "health": {"path": "/health/liveliness", "expect": {"status": 200}},
            }
        }
    },
}


@dataclass
class FakeOllama:
    """A scripted client: what is installed, what each verb reports, and what ran."""

    available: bool = True
    responding: bool = True
    ready_answers: list[bool] = field(default_factory=list)
    installed_models: tuple[str, ...] = ()
    pull_status: int = 0
    remove_status: int = 0
    pull_installs: bool = True
    digest: str | None = None
    pulls: list[str] = field(default_factory=list)
    removals: list[str] = field(default_factory=list)

    def install(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Replace every client call the command makes with this script."""
        monkeypatch.setattr(ollama, "available", lambda: self.available)
        monkeypatch.setattr(ollama, "responding", self.responds)
        monkeypatch.setattr(ollama, "installed", self.installed)
        monkeypatch.setattr(ollama, "show_digest", self.show_digest)
        monkeypatch.setattr(ollama, "stream", self.stream)

    def responds(self, _environment: context.Environment) -> bool:
        """Return the next scripted readiness answer, or the steady one."""
        if self.ready_answers:
            return self.ready_answers.pop(0)
        return self.responding

    def installed(self, _environment: context.Environment) -> tuple[str, ...]:
        """Return the scripted installed models."""
        return self.installed_models

    def show_digest(self, _model: str, _environment: context.Environment) -> str | None:
        """Return the scripted digest."""
        return self.digest

    def stream(self, argv: Sequence[str], _environment: context.Environment) -> int:
        """Record a pull or removal and apply it to the scripted installed set."""
        verb, model = argv[1], argv[2]
        if verb == "pull":
            self.pulls.append(model)
            if self.pull_status:
                return self.pull_status
            if self.pull_installs:
                self.installed_models = (*self.installed_models, model)
            return 0
        self.removals.append(model)
        if self.remove_status:
            return self.remove_status
        self.installed_models = tuple(
            name for name in self.installed_models if name != model
        )
        return 0


def write_document(root: Path, relative: str, document: JSON) -> None:
    """Rewrite one document inside the temporary checkout."""
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(document, indent=2) + "\n", encoding="utf-8")
