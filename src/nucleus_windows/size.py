"""Suffixed size-string parsing shared by VM provisioning.

Three implementations of this grammar exist and must agree:
``src/modules/lib/size.nix``, ``src/scripts/lib/size.sh``, and the PowerShell
module this replaces. The tests here pin the grammar, not one implementation of
it, so a divergence names the file that drifted.
"""

from __future__ import annotations

import re

"""Public API of this module."""
__all__ = ("parse",)

"""The grammar: digits, one optional space, then a case-sensitive suffix."""
_SIZE = re.compile(r"^([0-9]+) ?(kB|MB|GB|TB|kiB|MiB|GiB|TiB)$")

"""Decimal prefixes multiply by powers of ten, binary prefixes by powers of two."""
_FACTORS: dict[str, int] = {
    "kB": 1_000,
    "MB": 1_000_000,
    "GB": 1_000_000_000,
    "TB": 1_000_000_000_000,
    "kiB": 1_024,
    "MiB": 1_048_576,
    "GiB": 1_073_741_824,
    "TiB": 1_099_511_627_776,
}


class SizeError(ValueError):
    """A size string the grammar does not accept."""


def parse(size_string: str) -> int:
    """Return the exact byte count ``size_string`` names.

    The grammar is case-sensitive, so ``1KB`` and ``1KIB`` are rejected rather
    than read as their exact-case spellings.
    """
    matched = _SIZE.match(size_string)
    if matched is None:
        raise SizeError(
            f"invalid size string '{size_string}' "
            "(expected ^[0-9]+ ?(kB|MB|GB|TB|kiB|MiB|GiB|TiB)$)"
        )
    number, suffix = matched.groups()
    return int(number) * _FACTORS[suffix]
