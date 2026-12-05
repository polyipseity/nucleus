"""The suffixed size grammar every VM size field uses.

``src/scripts/lib/size.sh``, ``src/modules/lib/size.nix`` and
``src/platforms/Windows/modules/SizeStrings.ps1`` share one grammar:
``^[0-9]+ ?(kB|MB|GB|TB|kiB|MiB|GiB|TiB)$``. Decimal suffixes are powers of ten,
binary ones powers of two, one space before the suffix is allowed, and the
grammar is case-sensitive. The internal unit is integer bytes.
"""

import re
from collections.abc import Mapping
from types import MappingProxyType

from nucleus_vm import console

"""Public API of this module."""
__all__ = ("parse_size",)

"""The one grammar all three parsers accept."""
_PATTERN = re.compile(r"^([0-9]+) ?(kB|MB|GB|TB|kiB|MiB|GiB|TiB)$")

"""How many bytes one unit of each suffix holds."""
_FACTORS: Mapping[str, int] = MappingProxyType(
    {
        "MB": 1_000_000,
        "GB": 1_000_000_000,
        "TB": 1_000_000_000_000,
        "kiB": 1_024,
        "MiB": 1_048_576,
        "GiB": 1_073_741_824,
        "TiB": 1_099_511_627_776,
        "kB": 1_000,
    }
)


def parse_size(text: str) -> int:
    """Return the byte count ``text`` names, or abandon the run when malformed.

    A malformed string reaches ``console.error``, which writes the message and
    raises ``VmError``; the raise lives there so the message and the exit stay
    in one place.
    """
    match = _PATTERN.fullmatch(text)
    if match is None:
        console.error(
            f"invalid size string '{text}' "
            "(expected ^[0-9]+ ?(kB|MB|GB|TB|kiB|MiB|GiB|TiB)$)"
        )
    return int(match.group(1)) * _FACTORS[match.group(2)]
