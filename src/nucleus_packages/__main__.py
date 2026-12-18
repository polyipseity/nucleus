"""Run one managed-package verb as ``python -m nucleus_packages``."""

import sys

from nucleus import Invocation
from nucleus_packages import main

"""Public API of this module."""
__all__ = ("main",)

raise SystemExit(main(Invocation("packages", tuple(sys.argv[1:]), frozenset(), {})))
