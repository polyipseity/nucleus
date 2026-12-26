"""Shared test doubles for the logs suites."""

from dataclasses import dataclass, field
from pathlib import Path

from nucleus.core import stream

"""Public API of this test helper module."""
__all__ = ("Recorder",)


@dataclass
class Recorder:
    """Records every removal the command attempts, and answers for it."""

    calls: list[Path] = field(default_factory=list)
    arguments: list[tuple[stream.Report | None, str]] = field(default_factory=list)
    result: bool = True

    def __call__(self, path: Path, *, report: stream.Report | None, stage: str) -> bool:
        """Record one attempt and its report/stage options, then answer."""
        self.calls.append(path)
        self.arguments.append((report, stage))
        return self.result

    @property
    def paths(self) -> list[Path]:
        """Return just the attempted paths."""
        return self.calls
