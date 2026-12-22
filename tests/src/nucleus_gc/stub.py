"""Shared test doubles for the gc suites."""

from dataclasses import dataclass, field
from pathlib import Path

"""Public API of this test helper module."""
__all__ = ("Recorder",)


@dataclass
class Recorder:
    """Records every deletion the command attempts, and answers for it."""

    calls: list[tuple[Path, bool]] = field(default_factory=list)
    result: bool = True

    def __call__(self, path: Path, *, recursive: bool = False) -> bool:
        """Record one attempt and return the configured answer."""
        self.calls.append((path, recursive))
        return self.result

    @property
    def paths(self) -> list[Path]:
        """Return just the attempted paths."""
        return [path for path, _recursive in self.calls]
