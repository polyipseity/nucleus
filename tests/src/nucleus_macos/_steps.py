"""The process-recording fixture the macOS step suites share.

Every activation step runs external tools through ``_support.run``, so replacing
that one function makes a step observable without a real preference domain, a
real session, or a real build.
"""

import subprocess
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

import pytest

from nucleus_macos import _support

"""Public API of this test helper module."""
__all__ = ("Recorded", "Script", "Sleeper", "answer", "executable", "record")


@dataclass
class Recorded:
    """The argv sequences a step passed to the process runner."""

    calls: list[tuple[str, ...]] = field(default_factory=list)


def record(
    monkeypatch: pytest.MonkeyPatch,
    responses: Mapping[str, subprocess.CompletedProcess[str]] | None = None,
) -> Recorded:
    """Replace ``_support.run`` with a recorder and return its call log."""
    recorded = Recorded()
    answers = {} if responses is None else dict(responses)

    def fake(
        argv: Sequence[str], **_options: object
    ) -> subprocess.CompletedProcess[str]:
        """Record one call and return its canned result."""
        call = tuple(argv)
        recorded.calls.append(call)
        program = Path(call[0]).name
        if program in answers:
            return answers[program]
        if program == "id":
            return subprocess.CompletedProcess(
                list(call), 0, "1000\n" if call[1] == "-u" else "tester\n", ""
            )
        return subprocess.CompletedProcess(list(call), 0, "", "")

    monkeypatch.setattr(_support, "run", fake)
    monkeypatch.setattr(_support, "capture", fake)
    return recorded


def answer(
    argv: Sequence[str], returncode: int = 0, stdout: str = "", stderr: str = ""
) -> subprocess.CompletedProcess[str]:
    """Build one canned child result."""
    return subprocess.CompletedProcess(list(argv), returncode, stdout, stderr)


@dataclass
class Script:
    """Answer each process call from a fixed queue and record what ran."""

    answers: list[subprocess.CompletedProcess[str]] = field(default_factory=list)
    calls: list[tuple[str, ...]] = field(default_factory=list)

    def __call__(
        self, argv: Sequence[str], **_options: object
    ) -> subprocess.CompletedProcess[str]:
        """Record one call and return the next canned result."""
        call = tuple(argv)
        self.calls.append(call)
        if not self.answers:
            raise AssertionError(f"unexpected call: {call}")
        return self.answers.pop(0)


@dataclass
class Sleeper:
    """Record the seconds a step asks to sleep."""

    sleeps: list[float] = field(default_factory=list)

    def __call__(self, seconds: float) -> None:
        """Record one requested sleep instead of waiting."""
        self.sleeps.append(seconds)


def executable(path: Path) -> Path:
    """Write an empty executable so an availability check passes."""
    path.write_text("", encoding="utf-8")
    path.chmod(0o755)
    return path
