"""Run one managed-package verb as ``python -m nucleus_packages``."""

import sys

from nucleus_packages import main

"""Public API of this module."""
__all__ = ("main",)

raise SystemExit(main(sys.argv[1:]))
