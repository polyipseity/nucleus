"""Subprocess execution from an argv sequence, never a shell string."""

import subprocess
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

"""Public API of this module."""
__all__ = ("CommandFailed", "Completed", "run")


@dataclass(frozen=True, slots=True)
class Completed:
    """A finished child process and its separately captured streams."""

    argv: tuple[str, ...]
    returncode: int
    stdout: str
    stderr: str

    @property
    def ok(self) -> bool:
        """Return whether the child exited with status zero."""
        return self.returncode == 0


@dataclass(frozen=True, slots=True)
class CommandFailed(Exception):
    """A child process that exited non-zero while ``check`` was enabled."""

    completed: Completed

    def __post_init__(self) -> None:
        """Put the message in ``args``.

        The generated dataclass init skips ``Exception.__init__``, so the base
        constructor argument stays ``completed`` until this runs.
        """
        super().__init__(self.__str__())

    def __reduce__(self) -> tuple[type[CommandFailed], tuple[Completed]]:
        """Reconstruct from ``completed``, since ``args`` holds only the message."""
        return (type(self), (self.completed,))

    def __str__(self) -> str:
        """Name the executed program and its exit status."""
        argv0 = self.completed.argv[0]
        return f"{argv0} exited with status {self.completed.returncode}"


def run(
    argv: Sequence[str],
    *,
    cwd: Path | None = None,
    env: Mapping[str, str] | None = None,
    timeout: float | None = None,
    check: bool = True,
) -> Completed:
    """Run ``argv`` without a shell and return its captured result.

    Streams stay separate and are decoded as UTF-8 with replacement. A
    non-zero exit raises :class:`CommandFailed` when ``check`` is true, and a
    timeout raises :class:`TimeoutError` naming ``argv``. An empty ``argv``
    raises :class:`ValueError` before any child is spawned.
    """
    if not argv:
        raise ValueError("argv must not be empty")
    command = tuple(argv)
    try:
        finished: subprocess.CompletedProcess[bytes] = subprocess.run(
            command,
            cwd=cwd,
            env=env,
            timeout=timeout,
            capture_output=True,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise TimeoutError(f"timed out after {timeout}s: {command!r}") from exc
    completed = Completed(
        argv=command,
        returncode=finished.returncode,
        stdout=finished.stdout.decode("utf-8", errors="replace"),
        stderr=finished.stderr.decode("utf-8", errors="replace"),
    )
    if check and not completed.ok:
        raise CommandFailed(completed)
    return completed
