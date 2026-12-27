"""The ``nucleus gc`` command: clean caches, generations, logs, and stale artifacts."""

from nucleus_gc.cli import COMMAND_SPEC, main

"""Public API of this module."""
__all__ = ("COMMAND_SPEC", "main")
