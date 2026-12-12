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

"""Public API of this test configuration module (empty)."""
__all__ = ()


@pytest.fixture(autouse=True)
def _unprotect_temporary_links(request: pytest.FixtureRequest) -> Iterator[None]:
    """Clear ``uchg`` on the temporary links a test created, then unlink them.

    WHY here rather than per module: several suites drive the product's link steps,
    which protect every link they create so an application cannot rewrite the file
    behind it. On Darwin that flag also stops the temporary-directory cleanup from
    removing the tree, and the failure surfaces as an error on whichever test runs
    next, so it looked like an unrelated flake. Clearing through the product's own
    helper keeps the flag name in one place, and it is a no-op on Linux, where the
    same contract is enforced by detection instead of a flag.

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
