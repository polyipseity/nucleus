"""Entry point for ``python -m pssa_rule_benchmark``."""

import sys

from pssa_rule_benchmark.cli import main

"""Public API of this module (empty: the module is an entry point)."""
__all__ = ()

if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
