"""The ``nucleus logs`` command: append, inspect, rotate, and expire JSONL logs."""

from nucleus_logs.cli import COMMAND_SPEC, main

"""Public API of this module."""
__all__ = ("COMMAND_SPEC", "main")
