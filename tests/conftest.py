"""Shared pytest configuration for asynchronous tests.

The AnyIO plugin is configured here; tests across the repository simply
depend on the ``anyio_backend`` fixture or use ``@pytest.mark.anyio``.
"""

import os
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest

from nucleus.core import symlinks
from nucleus_windows.editors import vscode_config

"""Public API of this test configuration module (empty)."""
__all__ = ()

"""The variables a command writes into its own process for the children it runs."""
_PUBLISHED_ENV = (
    "MANAGED_PREF_DOMAINS",
    "NIX_CONFIG",
    "NIX_PATH",
    "NIX_STORE_BIN",
    "NUCLEUS_FLAKE_INPUTS_NIXPKGS",
    "NUCLEUS_NONINTERACTIVE",
    "NUCLEUS_REPO_ROOT",
    "NUCLEUS_USERNAME",
    "NUCLEUS_USER_ROOT",
    "PATH",
    "XDG_CONFIG_HOME",
    "XDG_DATA_HOME",
    "npm_config_python",
)


def _read_published_environment() -> dict[str, str | None]:
    """Return what each published variable holds now, with ``None`` for absent."""
    return {name: os.environ.get(name) for name in _PUBLISHED_ENV}


def _set_published_environment(values: dict[str, str | None]) -> None:
    """Put every published variable back to ``values``, removing the absent ones."""
    for name, value in values.items():
        if value is None:
            os.environ.pop(name, None)
        else:
            os.environ[name] = value


@pytest.fixture
def restore_published_environment() -> Iterator[None]:
    """Put the published variables back after a test that ran a command in-process.

    A suite whose tests run a command entry point inside the shared test process
    asks for this autouse, because the command publishes the checkout it resolved
    and the XDG directories it execs into on purpose and never withdraws them.
    ``monkeypatch`` cannot express that: its ``setenv`` and ``delenv`` only undo a
    change they make themselves, and ``delenv(name, raising=False)`` on an absent
    variable records no undo at all, so the value the command writes afterwards
    survives the test.
    """
    original = _read_published_environment()
    yield
    _set_published_environment(original)


def clear_color_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    """Clear every ambient colour variable so tests render deterministically."""
    for name in ("CLICOLOR_FORCE", "FORCE_COLOR", "NO_COLOR"):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture(autouse=True)
def _isolate_color_environment() -> Iterator[None]:
    """Remove ambient colour flags so every test renders deterministically."""
    # WHY a private monkeypatch: injecting the shared monkeypatch fixture into an
    # autouse fixture makes every test's own monkeypatch patches outlive the
    # temporary-link teardown, so its symlink and subprocess cleanup then sees
    # the test's stubs instead of the real tools.
    monkeypatch = pytest.MonkeyPatch()
    try:
        clear_color_environment(monkeypatch)
        yield
    finally:
        monkeypatch.undo()


@pytest.fixture(autouse=True)
def _fail_on_leaked_environment(request: pytest.FixtureRequest) -> Iterator[None]:
    """Fail a test that publishes a command's environment and leaves it behind.

    WHY here rather than per module: ``nucleus.core.repo.live_root``, the
    ``nucleus utils`` verbs, ``nucleus_apply.cli.main``, and
    ``nucleus_svc.daemons.caddy`` publish into their own process on purpose,
    because every later resolver and every child command must reach the same
    checkout and the same XDG directories, and the command then exits. A test that
    drives such an entry point in-process inherits the mutation, so every later
    test on the same xdist worker reads a directory that its owner has already
    deleted, and the damage surfaces as an unrelated file-not-found inside
    whichever test happens to run next. Restoring here keeps one leak from
    poisoning a neighbour; failing the leaking test names the culprit instead of
    the victim.

    A suite that publishes on purpose declares ``restore_published_environment``
    autouse in its own directory, whose fixture is set up after this one and torn
    down before it.
    """
    original = _read_published_environment()
    yield
    published = _read_published_environment()
    leaked = {
        name: (original[name], published[name])
        for name in _PUBLISHED_ENV
        if published[name] != original[name]
    }
    if not leaked:
        return
    _set_published_environment(original)
    detail = "; ".join(
        f"{name} went from {before!r} to {after!r}"
        for name, (before, after) in leaked.items()
    )
    raise AssertionError(
        f"{request.node.nodeid} left the published environment changed ({detail}); "
        "restore it, for example by making ``restore_published_environment`` "
        "autouse for the suite"
    )


@pytest.fixture(autouse=True)
def _unprotect_temporary_links(request: pytest.FixtureRequest) -> Iterator[None]:
    """Clear each host's delete protection on the temporary links, then unlink them.

    WHY here rather than per module: several suites drive the product's link steps,
    which protect every link they create so an application cannot rewrite the file
    behind it. On Darwin that flag also stops the temporary-directory cleanup from
    removing the tree, and the failure surfaces as an error on whichever test runs
    next, so it looked like an unrelated flake. Windows carries the same contract
    as a deny-delete ACE, which refuses the removal as well. Clearing through the
    product's own helper keeps each host's protection in one place, and it is a
    no-op on Linux, where the same contract is enforced by detection instead.

    ``request.node.funcargs`` is read after the test so only the tests that actually
    asked for ``tmp_path`` pay for the walk.
    """
    yield
    temporary = request.node.funcargs.get("tmp_path")
    if not isinstance(temporary, Path):
        return
    for root, directories, files in os.walk(temporary, followlinks=False):
        for name in (*directories, *files):
            candidate = Path(root) / name
            if not candidate.is_symlink():
                continue
            symlinks.unprotect_symlink("test teardown", candidate)
            if sys.platform == "win32":
                vscode_config._set_delete_protection(candidate, remove=True)
            # WHY: Windows records a link's target kind when it is created and
            # refuses to delete one that points at a directory, so only
            # RemoveDirectory removes it. On POSIX that call refuses a symlink
            # and unlink removes it.
            if sys.platform == "win32" and candidate.is_dir():
                candidate.rmdir()
            else:
                candidate.unlink()


@pytest.fixture
def anyio_backend():
    """Return the desired backend for AnyIO-based tests.

    Using a tuple with ``use_uvloop=True`` requests uvloop explicitly.
    AnyIO still handles platform differences (winloop on Windows) automatically.
    """
    return ("asyncio", {"use_uvloop": True})
