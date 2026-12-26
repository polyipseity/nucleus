"""Fixtures that keep every update test off the network, the lock, and the store.

Every child process goes through one recorder, so a test states the exact
answer an argv gets and asserts on what was asked. Nothing here reaches a real
tool, a real lockfile, or the repository checkout.
"""

import json
import sys
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import cast

import pytest

from nucleus.core import process, stream
from nucleus.core.process import Completed
from nucleus_update import context

"""Public API of this test configuration module (empty)."""
__all__ = ()


@dataclass
class Runner:
    """Answers every child from a table, returning an empty success otherwise."""

    calls: list[tuple[str, ...]] = field(default_factory=list)
    answers: dict[tuple[str, ...], Completed] = field(default_factory=dict)
    environments: list[dict[str, str] | None] = field(default_factory=list)
    real: bool = False
    hook: Callable[[tuple[str, ...]], None] | None = None

    def __call__(self, argv: list[str], **kwargs: object) -> Completed:
        """Record one call, run the test's hook, and answer it from the table.

        ``diff`` runs for real unless a test answers it: it is local, read-only,
        and its output is what ``--verify`` prints. ``hook`` lets a test write a
        file that a child with an unpredictable argv is expected to produce.
        """
        command = tuple(argv)
        self.calls.append(command)
        if self.hook is not None:
            self.hook(command)
        if self.real and command[0] == "diff" and command not in self.answers:
            return _REAL_RUN(
                command,
                display=stream.Display.LIVE,
                label="update",
                check=False,
                out=sys.stderr,
                err=sys.stderr,
            )
        environment = kwargs.get("env")
        self.environments.append(
            dict(cast("Mapping[str, str]", environment))
            if isinstance(environment, Mapping)
            else None
        )
        known = self.answers.get(command)
        if known is not None:
            return known
        return Completed(argv=command, returncode=0, stdout="", stderr="")

    def answer(
        self,
        *argv: str,
        stdout: str = "",
        stderr: str = "",
        returncode: int = 0,
    ) -> None:
        """Register the answer one exact argv receives."""
        self.answers[tuple(argv)] = Completed(
            argv=tuple(argv), returncode=returncode, stdout=stdout, stderr=stderr
        )

    def called(self, *argv: str) -> bool:
        """Return whether ``argv`` was run at least once."""
        return tuple(argv) in self.calls


"""The real runner, kept so ``diff`` can still answer for itself."""
_REAL_RUN = stream.run


@pytest.fixture(autouse=True)
def _clean_environment(
    monkeypatch: pytest.MonkeyPatch, restore_published_environment: None
) -> None:
    """Clear every variable the command reads so one test cannot seed another.

    The Windows export also publishes ``NUCLEUS_USER_ROOT`` for the children it
    runs, which is harmless for the short-lived process but would hand it to the
    next test on the same xdist worker, so the restore runs too.
    """
    for name in (
        "HOME",
        "MINIMUM_RELEASE_AGE",
        "NIX_CONFIG",
        "NIX_PATH",
        "NUCLEUS_FLAKE_INPUTS_NIXPKGS",
        "NUCLEUS_HOST",
        "NUCLEUS_OLLAMA_HOST",
        "NUCLEUS_RELEASE_AGES_FILE",
        "NUCLEUS_REPO_ROOT",
        "NUCLEUS_USER_ROOT",
        "UV_TOOL_DIR",
        "XDG_DATA_HOME",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("NO_COLOR", "1")


@pytest.fixture
def runner(monkeypatch: pytest.MonkeyPatch) -> Runner:
    """Replace every child invocation with the table-driven recorder."""
    recorder = Runner()
    monkeypatch.setattr(stream, "run", recorder)
    return recorder


@pytest.fixture
def commands(monkeypatch: pytest.MonkeyPatch) -> set[str]:
    """Declare the commands ``shutil.which`` resolves, and nothing else."""
    found = {
        "bun",
        "cargo",
        "code",
        "curl",
        "cursor",
        "diff",
        "gh",
        "jq",
        "nix",
        "ollama",
        "opencode",
        "pwsh",
        "rustc",
        "rustup",
        "scoop",
        "sops",
        "uv",
    }
    # WHY the platform spelling: a Windows host probes and spawns ``sops.exe``,
    # so the fixture must answer the name it is asked rather than the POSIX one.
    found.add(process.executable("sops"))
    monkeypatch.setattr(
        context.shutil,
        "which",
        lambda name: f"/stub/{name}" if name in found else None,
    )
    return found


@pytest.fixture
def home(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """Point the home and the data directories at the temporary directory.

    WHY ``USERPROFILE`` too: ``pathlib`` expands ``~`` from ``HOME`` on POSIX and
    from ``USERPROFILE`` on Windows, so one without the other left the probes
    reading the real profile on the Windows runner.
    """
    root = tmp_path / "home"
    root.mkdir()
    monkeypatch.setenv("HOME", str(root))
    monkeypatch.setenv("USERPROFILE", str(root))
    return root


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """Create a minimal checkout holding one lockfile."""
    root = tmp_path / "repo"
    (root / "src" / "lockfiles").mkdir(parents=True)
    (root / "src" / "nucleus_packages").mkdir(parents=True)
    (root / "src" / "lockfiles" / "lockfile.json").write_text(
        json.dumps({"updated": "2026-01-01T00:00:00Z", "bun": {"pi": "1.0.0"}})
    )
    return root


@pytest.fixture
def lockfile_path(repo: Path) -> Path:
    """Return the temporary checkout's lockfile path."""
    return repo / "src" / "lockfiles" / "lockfile.json"
