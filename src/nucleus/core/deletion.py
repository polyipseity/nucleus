"""The recoverable deletion transport order shared by every command."""

"""Public API of this module."""
__all__ = ("DELETION_TRANSPORTS",)

"""The recoverable deletion transports, in preference order."""
DELETION_TRANSPORTS: tuple[str, str] = ("safe-rm", "rip")
