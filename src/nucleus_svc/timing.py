"""The waits ``nucleus svc`` needs while a supervisor settles.

One module owns the call so a suite can replace it and no test spends the
polling budget the shell spent.
"""

import time

"""Public API of this module."""
__all__ = ("sleep",)


def sleep(seconds: float) -> None:
    """Wait ``seconds``, the one place a service poll spends wall-clock time."""
    time.sleep(seconds)
