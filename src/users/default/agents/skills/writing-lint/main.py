#!/usr/bin/env python
# /// script
# requires-python = ">=3.11"
# dependencies = [
#   "jsonschema==4.26.0",
#   # WHY: exact pins only; tests/src/users/default/agents/skills/writing-lint/test_writing_lint.py fails on a
#   # floating pin or an environment that installs something else.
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

from writing_lint.cli import main

"""Public API of this module."""
__all__ = ()

if __name__ == "__main__":
    raise SystemExit(main())
