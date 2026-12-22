"""Fixtures shared by the ``nucleus test`` suites.

The step runner publishes the ``PATH`` and restart-mark variables its
children read, and the tests here run it in process.
"""

import pytest

"""Public API of this test configuration module (empty)."""
__all__ = ()


@pytest.fixture(autouse=True)
def _published_environment_is_local(restore_published_environment: None) -> None:
    """Restore what the step runner publishes for the steps it spawns.

        Keeping the values would hand them to every later test on the same xdist
    worker, so the ``tests/conftest.py`` guard fails a suite that leaks without it.
    """
