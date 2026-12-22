"""Wiring tests for the eval-cache repair in ``nucleus utils shell run-nix``.

The one-shot repair ordering lives in ``tests/src/nucleus/core/test_nix.py``. This
suite proves ``nucleus utils shell run-nix`` reaches it with the caller's own
``NIX_CONFIG``, retries exactly once with ``eval-cache = false``, forwards the
retry's stdout, and writes one warning.
"""

import sys
from pathlib import Path

from tests.scripts_support import REPO_ROOT, environment, nucleus_command

"""Public API of this test module (empty)."""
__all__ = ()

"""The probe script recording each attempt's config, argv, and result."""
_PROBE_SCRIPT = """import os
import pathlib
import sys

state = pathlib.Path(os.environ["NUCLEUS_TEST_WIRING_DIR"])
calls = state / "calls"
with calls.open("a", encoding="utf-8") as handle:
    handle.write(" ".join(sys.argv[1:]) + "\\n")
attempts = sorted(state.glob("attempt-*.config"))
number = len(attempts) + 1
(state / f"attempt-{number}.config").write_text(
    os.environ.get("NIX_CONFIG", "<unset>") + "\\n", encoding="utf-8"
)
if number == 1:
    sys.stderr.write(
        "error: don't know how to recreate store derivation '/nix/store/aaa.drv'\\n"
    )
    raise SystemExit(42)
sys.stdout.write("repair-ok\\n")
"""


def test_run_nix_repairs_eval_cache_once_with_caller_config(tmp_path: Path) -> None:
    """The named defect retries once with the caller's NIX_CONFIG preserved."""
    probe = tmp_path / "nix_probe.py"
    probe.write_text(_PROBE_SCRIPT, encoding="utf-8")
    state = tmp_path / "wiring"
    state.mkdir()
    env = environment(
        NIX_CONFIG="max-jobs = 4",
        NO_COLOR="1",
        NUCLEUS_REPO_ROOT=str(REPO_ROOT),
        NUCLEUS_TEST_WIRING_DIR=str(state),
    )
    completed = nucleus_command(
        "utils",
        (
            "shell",
            "run-nix",
            sys.executable,
            str(probe),
            "build",
            "./src#probe",
        ),
        env=env,
    )
    assert completed.returncode == 0, (
        f"run-nix: named defect is repaired: rc={completed.returncode} "
        f"stderr={completed.stderr}"
    )
    calls = (state / "calls").read_text(encoding="utf-8").splitlines()
    assert len(calls) == 2, (
        f"run-nix: exactly one retry: expected 2 calls, found {len(calls)}"
    )
    first_config = (state / "attempt-1.config").read_text(encoding="utf-8")
    retry_config = (state / "attempt-2.config").read_text(encoding="utf-8")
    assert "eval-cache = false" in retry_config, (
        f"run-nix: retry disables eval cache: not found in {retry_config!r}"
    )
    assert "max-jobs = 4" in first_config, (
        f"run-nix: first attempt keeps caller config: not found in {first_config!r}"
    )
    assert "min-free = 0" not in first_config, (
        f"run-nix: first attempt is untouched by the repair: found in {first_config!r}"
    )
    assert "repair-ok" in completed.stdout, (
        f"run-nix: retry stdout reaches the caller: stdout={completed.stdout!r}"
    )
    warnings = completed.stderr.count("warning:")
    assert warnings == 1, (
        f"run-nix: exactly one warning: found {warnings} in {completed.stderr!r}"
    )
