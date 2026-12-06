"""SSH Ed25519 public key to age recipient conversion for SOPS age recipients.

Pure-Python equivalent of ``ssh-to-age -i``, used where the PowerShell module
``ConvertFrom-SshEd25519PublicKeyToAgePubKey`` used to be dot-sourced. The
accepted input, the result, and both failure messages are the original's.
"""

import base64

"""Public API of this module."""
__all__ = ("age_recipient",)

"""The bech32 character set, index to character (BIP-0173)."""
_CHARSET = "qpzry9x8gf2tvdw0s3jn54khce6mua7l"

"""Bech32 checksum generator coefficients over GF(2^30) (BIP-0173)."""
_GENERATOR = (0x3B6A57B2, 0x26508E6D, 0x1EA119FA, 0x3D4233DD, 0x2A1462B3)

"""The human-readable part age uses for recipients."""
_HRP = "age"

"""The prime of the Ed25519 field, 2**255 - 19."""
_FIELD = 2**255 - 19

"""Ed25519 keys are 32 bytes, as is the X25519 key derived from one."""
_KEY_LENGTH = 32

"""Prefix every failure carries, naming the PowerShell command being replaced."""
_PREFIX = "ConvertFrom-SshEd25519PublicKeyToAgePubKey"


class SshAgeError(ValueError):
    """An SSH public key line the conversion does not accept."""


def age_recipient(ssh_public_key_line: str) -> str:
    """Return the bech32 age recipient for an SSH Ed25519 public key line.

    ``ssh_public_key_line`` is a full OpenSSH line such as
    ``ssh-ed25519 AAAAC3NzaC1lZDI1NTE5... optional-comment``; the result is an
    ``age1...`` string that SOPS accepts as a recipient.
    """
    parts = ssh_public_key_line.strip().split()
    if len(parts) < 2 or parts[0] != "ssh-ed25519":
        got = parts[0] if parts else ""
        raise SshAgeError(
            f"{_PREFIX}: input must be an ssh-ed25519 public key line; got '{got}'."
        )
    blob = base64.b64decode(parts[1])

    # Skip the algorithm name: uint32 name-len + name-bytes (RFC 4253).
    offset = 4 + int.from_bytes(blob[0:4], "big")

    # Read the key data length (big-endian uint32); must be 32 for Ed25519.
    key_length = int.from_bytes(blob[offset : offset + 4], "big")
    offset += 4
    if key_length != _KEY_LENGTH:
        raise SshAgeError(
            f"{_PREFIX}: expected 32-byte Ed25519 key, got {key_length} bytes."
        )
    ed25519_key = blob[offset : offset + _KEY_LENGTH]

    # Ed25519 to X25519 via the birational map u = (1 + y) / (1 - y) mod p.
    # Only y is needed, so the x-sign bit (high bit of the last byte) is dropped.
    y = int.from_bytes(ed25519_key, "little") & ((1 << 255) - 1)

    # p + 1 - y keeps the denominator in range. Fermat: inv(a) = a^(p-2) mod p.
    numerator = (1 + y) % _FIELD
    denominator = (_FIELD + 1 - y) % _FIELD
    u = numerator * pow(denominator, _FIELD - 2, _FIELD) % _FIELD
    x25519_key = u.to_bytes(_KEY_LENGTH, "little")

    data = _convert_bits(x25519_key)
    checksum = _checksum(_hrp_expand(_HRP) + list(data) + [0] * 6)
    tail = "".join(_CHARSET[value] for value in checksum)
    return _HRP + "1" + "".join(_CHARSET[value] for value in data) + tail


def _convert_bits(key: bytes) -> list[int]:
    """Regroup ``key`` from 8-bit groups into 5-bit groups, zero-padded."""
    accumulator = 0
    bits = 0
    groups: list[int] = []
    for byte in key:
        accumulator = (accumulator << 8) | byte
        bits += 8
        while bits >= 5:
            bits -= 5
            groups.append((accumulator >> bits) & 0x1F)
    if bits > 0:
        groups.append((accumulator << (5 - bits)) & 0x1F)
    return groups


def _hrp_expand(hrp: str) -> list[int]:
    """Return the bech32 domain separation of ``hrp``: high bits, 0, low bits."""
    return (
        [ord(character) >> 5 for character in hrp]
        + [0]
        + [ord(character) & 31 for character in hrp]
    )


def _checksum(values: list[int]) -> list[int]:
    """Return the six bech32 checksum groups for ``values`` with zero padding."""
    accumulator = 1
    for value in values:
        top = accumulator >> 25
        accumulator = (accumulator & 0x1FFFFFF) << 5 ^ value
        for index in range(5):
            if (top >> index) & 1:
                accumulator ^= _GENERATOR[index]
    polymod = accumulator ^ 1
    return [(polymod >> (5 * index)) & 0x1F for index in range(5, -1, -1)]
