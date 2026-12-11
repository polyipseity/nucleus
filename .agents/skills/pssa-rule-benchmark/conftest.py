"""Test path anchoring for the benchmark suites.

pytest prepends a test module's own directory, so ``tests_benchmark`` could not
import the package that sits beside this file. pytest also prepends the directory
of every conftest it loads, and this is that directory.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

"""Public API of this module (empty: it only anchors the import path)."""
__all__ = ()
