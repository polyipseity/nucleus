"""Fixtures shared by the ``nucleus utils`` suites.

Every module here runs a command entry point inside the test process, and those
commands publish the checkout they resolve and the XDG directories they exec into.
"""

import pytest

"""Public API of this test configuration module (empty)."""
__all__ = ()


@pytest.fixture(autouse=True)
def _published_environment_is_local(restore_published_environment: None) -> None:
    """Restore what a ``nucleus utils`` command publishes for itself and its children.

    The commands publish their temporary checkout and XDG directories on purpose,
    which is harmless for the short-lived process they serve. Keeping them would
    hand them to every later test on the same xdist worker, so the
    tests/conftest.py guard fails any suite that leaks one without this declaration.
    """
