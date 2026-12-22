"""Fixtures shared by the ``nucleus apply`` suites.

The entry point publishes the checkout it resolved so the scripts it runs inherit
it, and the tests here run that entry point in-process.
"""

import pytest

"""Public API of this test configuration module (empty)."""
__all__ = ()


@pytest.fixture(autouse=True)
def _published_environment_is_local(restore_published_environment: None) -> None:
    """Restore the checkout ``nucleus apply`` publishes for its child scripts.

    ``nucleus_apply.cli.main`` publishes the live checkout on purpose so the
    activation scripts it runs find it, which is harmless for the short-lived
    command process. Keeping it would hand it to every later test on the same
    xdist worker, so the tests/conftest.py guard fails any suite that leaks one
    without this declaration.
    """
