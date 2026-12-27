"""Behavioural tests for `nucleus.core.nix`: the one targeted eval-cache repair."""

from collections.abc import Callable
from pathlib import Path

import pytest

from nucleus.core import nix, process

"""Public API of this test module (empty)."""
__all__ = ()

"""The stderr line the keep-derivations GC defect prints."""
_SIGNATURE = "error: don't know how to recreate store derivation '/nix/store/a.drv'"


def _completed(status: int, stderr: str = "", stdout: str = "") -> process.Completed:
    """Return a captured result with the given status and streams."""
    return process.Completed(
        argv=("nix", "build"), returncode=status, stdout=stdout, stderr=stderr
    )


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
    results = [_completed(42, _SIGNATURE), _completed(0)]
    attempt = _scripted(results, repairs)
    assert nix.run_repairing_eval_cache(attempt, warn=warnings.append) is results[1]
    assert repairs == [False, True]
    assert len(warnings) == 1
    assert nix.EVAL_CACHE_SIGNATURE in warnings[0]


def test_an_unrelated_failure_is_never_retried() -> None:
    """A failure the signature does not name returns its own result after one attempt."""
    repairs: list[bool] = []
    warnings: list[str] = []
    results = [_completed(37, "error: unrelated nix failure")]
    attempt = _scripted(results, repairs)
    returned = nix.run_repairing_eval_cache(attempt, warn=warnings.append)
    assert returned is results[0]
    assert returned.returncode == 37
    assert repairs == [False]
    assert warnings == []


def test_a_failed_retry_keeps_the_first_status() -> None:
    """Two attempts at most, and the result is the first one's, never the retry's."""
    repairs: list[bool] = []
    first = _completed(42, _SIGNATURE + "\nfirst tail")
    retry = _completed(9, "retry tail")
    attempt = _scripted([first, retry], repairs)
    assert nix.run_repairing_eval_cache(attempt, warn=lambda line: None) is first
    assert repairs == [False, True]


def test_a_clean_run_is_one_attempt_with_no_output() -> None:
    """A first-try success is never repaired and never announced."""
    repairs: list[bool] = []
    warnings: list[str] = []
    results = [_completed(0)]
    attempt = _scripted(results, repairs)
    assert nix.run_repairing_eval_cache(attempt, warn=warnings.append) is results[0]
    assert repairs == [False]
    assert warnings == []


def test_the_repair_does_not_retry_a_successful_first_attempt() -> None:
    """The signature check runs only after a failure, so stderr alone cannot trigger it."""
    repairs: list[bool] = []
    results = [_completed(0, _SIGNATURE)]
    attempt = _scripted(results, repairs)
    assert nix.run_repairing_eval_cache(attempt, warn=_no_warning) is results[0]
    assert repairs == [False]


def test_run_repairing_eval_cache_returns_concrete_completed_on_success_and_failed_retry() -> (
    None
):
    """Every path returns one completed child, and a failed retry keeps the first."""
    clean = _completed(0, stdout="ok")
    assert (
        nix.run_repairing_eval_cache(lambda _repair: clean, warn=_no_warning) is clean
    )
    first = process.Completed(
        argv=("nix", "build", "./src#probe"),
        returncode=42,
        stdout="",
        stderr=f"{_SIGNATURE}\nfirst child tail\n",
    )
    retry_ok = process.Completed(
        argv=("nix", "build", "./src#probe"),
        returncode=0,
        stdout="repaired",
        stderr="",
    )
    repairs: list[bool] = []
    assert (
        nix.run_repairing_eval_cache(
            _scripted([first, retry_ok], repairs), warn=lambda line: None
        )
        is retry_ok
    )
    repairs = []
    retry_failed = _completed(9, "retry child tail")
    returned = nix.run_repairing_eval_cache(
        _scripted([first, retry_failed], repairs), warn=lambda line: None
    )
    assert returned is first
    assert returned.argv == first.argv
    assert returned.returncode == 42
    assert returned.stderr == first.stderr
    assert repairs == [False, True]
    docstring = nix.run_repairing_eval_cache.__doc__ or ""
    assert "first attempt's command, status, and stderr" in docstring
    assert "one concrete child and one tail" in docstring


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
