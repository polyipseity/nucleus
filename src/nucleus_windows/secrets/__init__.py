"""Windows secret helpers, ported from the PowerShell secrets modules.

Each module answers the same question its PowerShell predecessor answered, with
the same accepted input and the same failure, so a Windows apply run can call
Python where it used to dot-source a module.
"""

"""Public API of this module."""
__all__: tuple[str, ...] = ()
