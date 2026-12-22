"""Fixtures shared by the Windows platform suites.

The setup steps publish the ``PATH`` and ``npm_config_python`` their
child tools read, and the tests here run them in process.
"""

import pytest

"""Public API of this test configuration module (empty)."""
__all__ = ()


@pytest.fixture(autouse=True)
def _published_environment_is_local(restore_published_environment: None) -> None:
    """Restore what a Windows setup step publishes for the tools it spawns.

        Keeping the values would hand them to every later test on the same xdist
    worker, so the ``tests/conftest.py`` guard fails a suite that leaks without it.
    """
