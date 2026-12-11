"""Per-rule PSScriptAnalyzer benchmark: the timing driver around the analyzer.

The analyzer itself is PowerShell and stays there; this package owns rule
selection, the process fan-out, the deadline, the aggregation, the resume merge
against a recorded results file, and the report.
"""

"""Public API of this package (empty: the modules are the surface)."""
__all__ = ()
