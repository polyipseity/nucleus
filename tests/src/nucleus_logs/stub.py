"""Shared test doubles for the logs suites."""

from dataclasses import dataclass, field
from pathlib import Path

"""Public API of this test helper module."""
__all__ = ("Recorder",)


@dataclass
class Recorder:
    """Records every removal the command attempts, and answers for it."""

    calls: list[Path] = field(default_factory=list)
    result: bool = True

    def __call__(self, path: Path) -> bool:
        """Record one attempt and return the configured answer."""
        self.calls.append(path)
        return self.result

    @property
    def paths(self) -> list[Path]:
        """Return just the attempted paths."""
        return self.calls
