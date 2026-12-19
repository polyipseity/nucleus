"""Run one ported macOS activation step by module name."""

import sys

from nucleus_macos.cli import main

"""Public API of this module (empty)."""
__all__ = ()

raise SystemExit(main(sys.argv[1:]))
