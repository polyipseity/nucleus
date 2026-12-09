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
__all__ = ("Recorded", "answer", "record")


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

    def fake(argv: Sequence[str]) -> subprocess.CompletedProcess[str]:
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
    return recorded


def answer(
    argv: Sequence[str], returncode: int = 0, stdout: str = "", stderr: str = ""
) -> subprocess.CompletedProcess[str]:
    """Build one canned child result."""
    return subprocess.CompletedProcess(list(argv), returncode, stdout, stderr)
