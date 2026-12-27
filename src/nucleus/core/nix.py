"""The one targeted eval-cache repair around a nix invocation.

A keep-derivations GC pass can remove a derivation the eval cache still names,
and that combination reports the signature below. This is a repair for one named
defect class, not a fallback: the signature must match before the single
eval-cache-disabled retry, and a retry that fails returns the first attempt's
completed result, so a real failure is never reported as the retry's.

``nucleus apply`` and ``nucleus utils shell run-nix`` both run nix and both need
this, so the ordering lives here once. Each attempt builds its own environment,
so the retry's ``NIX_CONFIG`` stays local to that attempt.
"""

from collections.abc import Callable
from pathlib import Path

from nucleus.core.process import Completed

"""Public API of this module."""
__all__ = (
    "EVAL_CACHE_REPAIR",
    "EVAL_CACHE_SIGNATURE",
    "flake_input_nixpkgs_installable",
    "repair_config",
    "run_repairing_eval_cache",
)

"""The stderr signature of the keep-derivations GC defect (NixOS/nix PR #15616)."""
EVAL_CACHE_SIGNATURE = "don't know how to recreate store derivation"

"""The configuration line the single retry adds."""
EVAL_CACHE_REPAIR = "eval-cache = false"


def flake_input_nixpkgs_installable(root: Path) -> str:
    """Return the checkout flake's lock-pinned nixpkgs installable for ``root``."""
    return f"{root / 'src'}#flakeInputs.nixpkgs.outPath"


def repair_config(current: str) -> str:
    """Return ``current`` with the repair line appended, for one retry's environment."""
    if current:
        return f"{current}\n{EVAL_CACHE_REPAIR}"
    return EVAL_CACHE_REPAIR


def run_repairing_eval_cache(
    attempt: Callable[[bool], Completed], *, warn: Callable[[str], None]
) -> Completed:
    """Run one attempt and return its completed result, retrying once for the named defect.

    ``attempt`` is called with ``False`` first, and with ``True`` only when that
    run failed with :data:`EVAL_CACHE_SIGNATURE` on stderr; a ``True`` call
    extends its own ``NIX_CONFIG`` through :func:`repair_config`. A failed retry
    returns ``first``, keeping the first attempt's command, status, and stderr so
    the failure summary reports one concrete child and one tail. A retry that
    succeeds returns ``retry``.
    """
    first = attempt(False)
    if first.ok:
        return first
    if EVAL_CACHE_SIGNATURE not in first.stderr:
        return first
    warn(
        f"detected {EVAL_CACHE_SIGNATURE} (NixOS/nix PR #15616, keep-derivations "
        "GC); retrying once with eval-cache = false"
    )
    retry = attempt(True)
    return retry if retry.ok else first
