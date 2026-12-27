"""Behavioural tests for `nucleus.core.nix`: the one targeted eval-cache repair."""

from collections.abc import Callable
from pathlib import Path

import pytest

from nucleus.core import nix, process

"""Public API of this test module (empty)."""
__all__ = ()

"""The stderr line the keep-derivations GC defect prints."""
_SIGNATURE = "error: don't know how to recreate store derivation '/nix/store/a.drv'"


def _completed(status: int, stderr: str = "") -> process.Completed:
    """Return a captured result with the given status and stderr."""
    return process.Completed(argv=(), returncode=status, stdout="", stderr=stderr)


def _scripted(
    results: list[process.Completed], repairs: list[bool]
) -> Callable[[bool], process.Completed]:
    """Return an attempt that records whether it was asked to repair."""

    def attempt(repair: bool) -> process.Completed:
        """Record the repair flag and replay the next scripted result."""
        repairs.append(repair)
        return results[len(repairs) - 1]

    return attempt


def test_the_retry_configuration_carries_the_caller_lines() -> None:
    """A caller's own ``NIX_CONFIG`` survives the repair line."""
    assert nix.repair_config("max-jobs = 4") == "max-jobs = 4\neval-cache = false"
    assert nix.repair_config("") == "eval-cache = false"


def test_the_named_defect_is_repaired_once_with_one_warning() -> None:
    """The signature buys exactly one retry, with the repair, and one line saying so."""
    repairs: list[bool] = []
    warnings: list[str] = []
    attempt = _scripted([_completed(42, _SIGNATURE), _completed(0)], repairs)
    assert nix.run_repairing_eval_cache(attempt, warn=warnings.append) == 0
    assert repairs == [False, True]
    assert len(warnings) == 1
    assert nix.EVAL_CACHE_SIGNATURE in warnings[0]


def test_an_unrelated_failure_is_never_retried() -> None:
    """A failure the signature does not name returns its own status after one attempt."""
    repairs: list[bool] = []
    warnings: list[str] = []
    attempt = _scripted([_completed(37, "error: unrelated nix failure")], repairs)
    assert nix.run_repairing_eval_cache(attempt, warn=warnings.append) == 37
    assert repairs == [False]
    assert warnings == []


def test_a_failed_retry_keeps_the_first_status() -> None:
    """Two attempts at most, and the status is the first one's, never the retry's."""
    repairs: list[bool] = []
    attempt = _scripted([_completed(42, _SIGNATURE), _completed(9)], repairs)
    assert nix.run_repairing_eval_cache(attempt, warn=lambda line: None) == 42
    assert repairs == [False, True]


def test_a_clean_run_is_one_attempt_with_no_output() -> None:
    """A first-try success is never repaired and never announced."""
    repairs: list[bool] = []
    warnings: list[str] = []
    attempt = _scripted([_completed(0)], repairs)
    assert nix.run_repairing_eval_cache(attempt, warn=warnings.append) == 0
    assert repairs == [False]
    assert warnings == []


def test_the_repair_does_not_retry_a_successful_first_attempt() -> None:
    """The signature check runs only after a failure, so stderr alone cannot trigger it."""
    repairs: list[bool] = []
    attempt = _scripted([_completed(0, _SIGNATURE)], repairs)
    assert nix.run_repairing_eval_cache(attempt, warn=_no_warning) == 0
    assert repairs == [False]


def test_flake_input_nixpkgs_installable_anchors_checkout_flake(
    tmp_path: Path,
) -> None:
    """The installable names the checkout's own flake under ``root``, spaces included."""
    root = tmp_path / "checkout with spaces"
    assert nix.flake_input_nixpkgs_installable(root) == (
        f"{root / 'src'}#flakeInputs.nixpkgs.outPath"
    )


def _no_warning(line: str) -> None:
    """Fail the test when a path that must stay silent writes a warning."""
    pytest.fail(f"unexpected warning: {line}")
