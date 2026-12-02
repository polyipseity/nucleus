#!/usr/bin/env python
# /// script
# requires-python = ">=3.11"
# dependencies = [
#   "jsonschema==4.26.0",
#   # WHY: nltk tracks the flake-locked nixpkgs pin; tests/scripts/writing-lint-tests.sh fails when the two drift.
#   "nltk==3.10.3",
#   "textstat==0.7.13",
# ]
# ///
"""Deterministic readability checks for human-facing text."""

import sys
from pathlib import Path

# WHY: the package lives beside this script, so anchor imports to its location
# instead of depending on the caller's working directory.
sys.path.insert(0, str(Path(__file__).resolve().parent))

from writing_lint.cli import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
