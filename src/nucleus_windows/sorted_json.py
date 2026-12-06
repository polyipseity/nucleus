"""Deterministic JSON serialization for committed Windows artifacts.

Committed JSON must be byte-stable so a diff shows only real changes. The
PowerShell predecessor (``JsonSort.ps1``) sorted the value itself and then relied
on ``ConvertTo-Json``; ``nucleus.core.jsonio`` already produces that exact
contract, so this module delegates and owns nothing new.

Two pieces of the PowerShell surface are deliberately not carried over:

* ``-Depth`` exists only because ``ConvertTo-Json`` refuses deeper documents.
  Python has no such limit and no caller here passed another value, so the
  parameter is omitted rather than accepted and ignored.
* The PowerShell round also sorted all-string arrays. ``jsonio`` preserves array
  order, which is the repository rule for lists, and no committed artifact the
  Windows tooling writes is an all-string array.
"""

from nucleus.core import jsonio

"""Public API of this module."""
__all__ = ("dumps",)


def dumps(value: jsonio.JSON) -> str:
    """Serialize ``value`` with sorted keys, two-space indent, one trailing newline."""
    return jsonio.dumps(value)
