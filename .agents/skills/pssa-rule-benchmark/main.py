#!/usr/bin/env python
"""Benchmark each PSScriptAnalyzer rule in its own process, then report its cost."""

import sys
from pathlib import Path

# WHY: the package lives beside this script, so anchor imports to its location
# instead of depending on the caller's working directory.
sys.path.insert(0, str(Path(__file__).resolve().parent))

from pssa_rule_benchmark.cli import main  # noqa: E402

"""Public API of this module (empty: the script is the entry point)."""
__all__ = ()

if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
