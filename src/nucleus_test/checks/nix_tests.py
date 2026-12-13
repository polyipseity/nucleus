"""Step 01: every Nix test file evaluates, and each one forces its assertions.

Two rules stay separate because they fail for different reasons. The guard
reads the files and refuses two shapes that evaluate cleanly while testing
nothing: a ``builtins.seq`` wrapper whose ``builtins.deepSeq`` is a partial
application, which never forces the tests, and a file that only counts
assertions with ``builtins.length`` without forcing them. The evaluation then
runs ``nix-instantiate --eval --strict`` over every test file, one at a time,
so a failure is attributable to its own file.

The Windows twin keeps the same two rules in
``src/scripts/lib/nix-test-eval.ps1``; the rules here are pinned by the test
beside this module.
"""

import os
import re
import sys
from pathlib import Path

from nucleus.core.steps import call
from nucleus_test import report
from nucleus_test.registration import RunContext, register_step

"""Public API of this module."""
__all__ = ("run",)

"""The step's stable id."""
_ID = "nix-tests"

"""The step's position in the run."""
_NUMBER = 1

"""The step's display name."""
_NAME = "Nix test suite"

"""A ``builtins.seq`` that discards the ``builtins.deepSeq`` it wraps."""
_DISCARDED = re.compile(
    r"^\s*builtins\.seq\s*\(\s*builtins\.deepSeq\s+[A-Za-z_][A-Za-z0-9_]*\s*\)"
)

"""How a file counts its assertions instead of forcing them."""
_COUNTED = re.compile(r"builtins\.length\s+(allTests|all_tests)")

"""The sentinel a counted test file also carries."""
_COUNTED_SENTINEL = "success = true"

"""What a file that does force its assertions contains."""
_FORCED = re.compile(
    r"builtins\.(seq|deepSeq|all|filter)|^\s*assert\s",
    re.MULTILINE,
)

"""The trailing advice the guard prints when it refuses a file."""
_ADVICE = (
    "  Force evaluation of every test file — see "
    ".agents/instructions/testing.instructions.md."
)


def run(context: RunContext, paths: tuple[str, ...]) -> int:
    """Guard every test file, then evaluate it, returning 1 when any phase failed.

    ``paths`` is unused: ``nucleus test`` takes no positional argument, and the
    runner hands the whole ``tests`` tree to a whole-tree run.
    """
    del paths
    if not _pin(context):
        return 1
    if not _guard(context):
        return 1
    failed = _evaluate(context)
    if failed:
        report.print_step_error(context, "FAILED Nix tests:")
        for path in failed:
            report.print_raw(f"{path}\n")
        return 1
    report.print_step_message(context, "all Nix tests passed.")
    return 0


def _pin(context: RunContext) -> bool:
    """Point ``<nixpkgs>`` at the flake-locked input, or report why it cannot.

    Validating against this machine's channel is non-reproducible and breaks
    where the channel is unreachable, so the pin is built from the flake and
    cached in the environment for the later steps that read it.
    """
    pinned = os.environ.get("NUCLEUS_PINNED_NIXPKGS", "")
    if not pinned:
        completed = call(
            context,
            (
                "nix",
                "build",
                "--no-link",
                "--print-out-paths",
                f"{context.repo_root}/src#flakeInputs",
            ),
        )
        out = completed.stdout.strip()
        if not completed.ok:
            report.print_step_error(
                context,
                "failed to build the flakeInputs derivation from "
                f"{context.repo_root}/src — cannot pin <nixpkgs>",
            )
            report.print_step_error(
                context,
                "hint: if nixpkgs fetch/GC/403 blocks resolution, pre-pin and "
                'rerun with NUCLEUS_PINNED_NIXPKGS="$NIX_PATH_PIN" nucleus test '
                "(no NIX_PATH=, no nix_path prefix)",
            )
            # WHY no body dump here: the shell let the build's own stderr through,
            # so the reason the pin failed is already in this step's capture.
            report.print_raw(completed.stdout + completed.stderr)
            return False
        if not (Path(out) / "nixpkgs").is_dir():
            report.print_step_error(
                context,
                f"flakeInputs output {out} has no nixpkgs/ directory — cannot pin "
                "<nixpkgs>",
            )
            return False
        pinned = f"{out.rstrip('/')}/nixpkgs"
    os.environ["NUCLEUS_PINNED_NIXPKGS"] = pinned
    os.environ["NIX_PATH"] = f"nixpkgs={pinned}"
    return True


def _guard(context: RunContext) -> bool:
    """Refuse a test file that evaluates cleanly while testing nothing."""
    hits = 0
    for path in context.nix_files:
        text = _read(context.repo_root / path)
        if text is None:
            report.print_step_warning(context, f"{path}: cannot be read")
            hits += 1
            continue
        for number, line in enumerate(text.splitlines(), start=1):
            if _DISCARDED.search(line):
                report.print_step_warning(context, f"{path}:{number}:{line}")
                hits += 1
        if (
            _COUNTED.search(text)
            and _COUNTED_SENTINEL in text
            and not _FORCED.search(text)
        ):
            report.print_step_warning(
                context,
                f"{path}: Nix tests are only counted via builtins.length but never "
                "forced — assertions are silently skipped (see "
                ".agents/instructions/testing.instructions.md)",
            )
            hits += 1
    if hits:
        report.print_step_warning(context, _ADVICE)
        return False
    return True


def _evaluate(context: RunContext) -> tuple[str, ...]:
    """Evaluate each test file in order and return the ones that failed."""
    failed: list[str] = []
    for path in context.nix_files:
        completed = call(context, ("nix-instantiate", "--eval", "--strict", path))
        if context.quiet:
            if not completed.ok:
                report.print_raw(f"FAIL: {path}\n", stream=sys.stderr)
                report.print_raw(completed.stdout + completed.stderr, stream=sys.stderr)
                failed.append(path)
            continue
        report.print_raw(f"Testing: {path}\n", stream=sys.stderr)
        report.print_raw(completed.stdout + completed.stderr)
        if completed.ok:
            report.print_raw(f"PASS: {path}\n", stream=sys.stderr)
        else:
            report.print_raw(f"FAIL: {path}\n", stream=sys.stderr)
            failed.append(path)
    return tuple(failed)


def _read(path: Path) -> str | None:
    """Return the text of ``path``, or ``None`` when it cannot be read."""
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None


register_step(
    _NUMBER, _ID, _NAME, run, requires=("nix",), tools=("nix", "nix-instantiate")
)
