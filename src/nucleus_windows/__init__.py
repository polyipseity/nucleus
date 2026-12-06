"""Windows host helpers, ported from the PowerShell module of the same purpose.

Every function answers the same question its PowerShell predecessor answered,
with the same accepted input and the same failure. Nothing here needs a Windows
machine to run, which is why these helpers came first: they are the leaves the
rest of the platform module stands on, and their behaviour is exactly what the
tests assert.

The commands that drive a real Windows service, registry key, or DSC resource
stay in PowerShell until they have a Python form that a Windows run can prove.
"""

"""Public API of this module."""
__all__: tuple[str, ...] = ()
