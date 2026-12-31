"""The shared disk-space policy every host reads from one JSON document."""

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import cast

from nucleus.core import jsonio
from nucleus.core.jsonio import JSON

"""Public API of this module."""
__all__ = (
    "Policy",
    "SpaceError",
    "filesystem_path",
    "load",
    "minimum",
    "size_text",
)

"""The policy file shipped with the shared nucleus package."""
_DEFAULT_PATH = Path(__file__).parent.parent / "space-policy.json"

"""The keys a policy document may carry."""
_ALLOWED_KEYS = frozenset({"$schema", "minFreeBytes", "maxFreeBytes"})


class SpaceError(ValueError):
    """Raised when the shared space policy is missing, malformed, or invalid."""


@dataclass(frozen=True, slots=True)
class Policy:
    """The minimum and maximum free-space byte thresholds."""

    min_free_bytes: int
    max_free_bytes: int


def load(path: Path | None = None) -> Policy:
    """Read and validate one policy document, raising SpaceError on any failure."""
    selected = _DEFAULT_PATH if path is None else path
    try:
        document = jsonio.read(selected)
    except (OSError, ValueError) as error:
        raise SpaceError(
            f"could not read space policy '{selected}': {error}"
        ) from error
    body = _object(document)
    if body is None:
        raise SpaceError(f"space policy '{selected}' must be a JSON object")
    unknown = sorted(set(body) - _ALLOWED_KEYS)
    if unknown:
        raise SpaceError(
            f"space policy '{selected}' has unsupported keys, "
            f"count {len(unknown)}: {', '.join(unknown)}"
        )
    schema = body.get("$schema")
    if schema is not None and not isinstance(schema, str):
        raise SpaceError(f"space policy '{selected}' has a non-string $schema")
    minimum_free = _bytes(body, "minFreeBytes", selected)
    maximum_free = _bytes(body, "maxFreeBytes", selected)
    if maximum_free < minimum_free:
        raise SpaceError(
            f"space policy '{selected}' requires maxFreeBytes {maximum_free} "
            f">= minFreeBytes {minimum_free}"
        )
    return Policy(min_free_bytes=minimum_free, max_free_bytes=maximum_free)


def minimum(policy: Policy) -> int:
    """Return the policy's configured minimum free bytes."""
    return policy.min_free_bytes


def filesystem_path(root: Path, *, system: str) -> Path:
    """Return the store filesystem when it exists, else the repository src tree."""
    candidate = Path(system)
    if candidate.exists():
        return candidate
    return root / "src"


def size_text(value: int) -> str:
    """Format a byte count as both MiB and GiB text."""
    mib = value / (1024 * 1024)
    gib = value / (1024 * 1024 * 1024)
    return f"{mib:.0f} MiB ({gib:.1f} GiB)"


def _object(value: JSON) -> Mapping[str, JSON] | None:
    """Return ``value`` as a JSON object mapping, or None for another shape."""
    if isinstance(value, Mapping):
        # WHY: narrowing the recursive `JSON` alias drops the type arguments of
        # its `Mapping` member, so restore what `isinstance` just proved.
        return cast("Mapping[str, JSON]", value)
    return None


def _bytes(body: Mapping[str, JSON], key: str, source: Path) -> int:
    """Return one nonnegative integer field or raise SpaceError naming its source."""
    value = body.get(key)
    if isinstance(value, bool) or not isinstance(value, int):
        raise SpaceError(f"space policy '{source}' requires integer {key}")
    if value < 0:
        raise SpaceError(f"space policy '{source}' requires nonnegative {key}")
    return value
