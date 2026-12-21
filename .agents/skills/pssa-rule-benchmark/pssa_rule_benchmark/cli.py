"""Benchmarking one rule at a time, and reporting what each run cost.

The task matrix is every enabled rule times ``--runs``, shuffled globally under a
printed seed, and each task is one fresh ``pwsh`` process running one rule. A task
that times out, exits non-zero, or answers outside the engine's contract keeps its
own row and contributes no duration, so a rule with no recorded run is reported as
unmeasured instead of as a fast one. Results are checkpointed every ten tasks, and
the aggregate merges with whatever the results file already held.
"""

import argparse
import os
import random
import sys
import tempfile
import time
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from nucleus.core import jsonio, output
from nucleus.core.jsonio import JSON
from nucleus.core.output import Printer
from nucleus.core.tree import Tree, TreeError
from pssa_rule_benchmark import aggregate, engine
from pssa_rule_benchmark.aggregate import (
    Attempt,
    Measured,
    RuleStats,
    RuleSummary,
    Unmeasured,
)

"""Public API of this module."""
__all__ = ("main",)

"""The F1 label every line of this tool carries."""
_COMMAND = "pssa-rule-benchmark"

"""The skill directory the settings and the results file are resolved from."""
_SKILL_DIR = Path(__file__).resolve().parent.parent

"""The analyzer settings file the skill bundles."""
_SETTINGS_NAME = "PSScriptAnalyzerSettings.psd1"

"""The results file the skill ships and rewrites by default."""
_RESULTS_NAME = "pssa-rule-benchmark-results.json"

"""The shared PowerShell version guard, relative to the checkout."""
_GUARD = Path("src") / "nucleus_utils" / "shell" / "pwsh-guard.ps1"

"""How many runs per rule one task matrix holds when the caller names none."""
_DEFAULT_RUNS = 3

"""How many seconds the rule listing may take, which no rule is timed by."""
_CATALOG_TIMEOUT = 120.0

"""How many seconds one rule's process may run before its row is unmeasured."""
_DEFAULT_TIMEOUT = 600.0

"""After how many tasks the rows recorded so far are written beside the results."""
_CHECKPOINT_EVERY = 10

"""How many rules each per-rule table shows."""
_TABLE_ROWS = 10

"""The upper bound of a generated seed, which stays inside a PowerShell ``int``."""
_SEED_LIMIT = 2**31

"""The columns the per-rule tables show, in order."""
_COLUMNS = (
    "RuleName",
    "Severity",
    "MeanMs",
    "MinMs",
    "MaxMs",
    "StdDevMs",
    "MedianMs",
    "MeanDiagCount",
)


class BenchmarkError(Exception):
    """The benchmark cannot run against this checkout, or with these arguments."""


@dataclass(frozen=True, slots=True)
class Options:
    """The parsed command line, with every value already narrowed."""

    runs: int
    results_file: Path
    skip_existing: bool
    rules: tuple[str, ...] | None
    seed: int | None
    timeout: float


def main(argv: Sequence[str]) -> int:
    """Run the benchmark with ``argv`` and return its exit status."""
    options = _options(argv)
    printer = Printer(
        command=_COMMAND,
        palette=output.palette(),
        stdout=sys.stdout,
        stderr=sys.stderr,
    )
    try:
        return _benchmark(options, printer)
    except (
        BenchmarkError,
        OSError,
        TreeError,
        engine.EngineError,
        aggregate.ResultError,
        ValueError,
    ) as error:
        return printer.error(str(error))


def _options(argv: Sequence[str]) -> Options:
    """Parse ``argv`` into :class:`Options`.

    Raises:
        SystemExit: When argparse prints help or refuses an argument.
    """
    parser = argparse.ArgumentParser(
        prog=_COMMAND,
        description="Time every enabled PSScriptAnalyzer rule in its own process.",
    )
    parser.add_argument(
        "--runs",
        type=_positive,
        default=_DEFAULT_RUNS,
        help=f"runs per rule (default: {_DEFAULT_RUNS})",
    )
    parser.add_argument(
        "--results-file",
        type=Path,
        default=_SKILL_DIR / _RESULTS_NAME,
        help=f"where to write the aggregated results (default: {_RESULTS_NAME})",
    )
    parser.add_argument(
        "--skip-existing",
        action="store_true",
        help="skip rules the results file already records --runs times",
    )
    parser.add_argument(
        "--rules",
        type=_names,
        default=None,
        help="comma-separated rule names to benchmark (default: every enabled rule)",
    )
    parser.add_argument(
        "--seed",
        type=int,
        default=None,
        help="shuffle seed, which the run prints when it generates one",
    )
    parser.add_argument(
        "--timeout",
        type=_positive_seconds,
        default=_DEFAULT_TIMEOUT,
        help=f"seconds one rule may run (default: {_DEFAULT_TIMEOUT:g})",
    )
    arguments = parser.parse_args(argv)
    return Options(
        runs=arguments.runs,
        results_file=arguments.results_file,
        skip_existing=arguments.skip_existing,
        rules=arguments.rules,
        seed=arguments.seed,
        timeout=arguments.timeout,
    )


def _positive(text: str) -> int:
    """Return ``text`` as a positive integer, or refuse it."""
    value = int(text)
    if value < 1:
        raise argparse.ArgumentTypeError(f"must be at least 1 (got {value})")
    return value


def _names(text: str) -> tuple[str, ...]:
    """Return ``text`` as the comma-separated rule names it lists, or refuse it."""
    names = tuple(name.strip() for name in text.split(","))
    if not names or any(not name for name in names):
        raise argparse.ArgumentTypeError(f"names no rule: {text!r}")
    return names


def _positive_seconds(text: str) -> float:
    """Return ``text`` as a positive number of seconds, or refuse it."""
    value = float(text)
    if value <= 0:
        raise argparse.ArgumentTypeError(f"must be greater than 0 (got {value:g})")
    return value


def _benchmark(options: Options, printer: Printer) -> int:
    """Run every task the matrix holds and write the merged results.

    Raises:
        BenchmarkError: When the checkout supplies no guard or settings, or the
            settings enable no rule.
    """
    root = Path.cwd()
    guard = root / _GUARD
    if not guard.is_file():
        raise BenchmarkError(
            f"no PowerShell guard at {guard}: "
            "run the benchmark from the repository root"
        )
    settings = _SKILL_DIR / _SETTINGS_NAME
    if not settings.is_file():
        raise BenchmarkError(f"no analyzer settings at {settings}")
    seed = (
        options.seed
        if options.seed is not None
        else random.SystemRandom().randrange(_SEED_LIMIT)
    )
    paths = _paths(root, options, printer)
    with tempfile.TemporaryDirectory(prefix="nucleus-pssa-benchmark-") as scratch:
        script = engine.install(Path(scratch))
        catalog = engine.read_catalog(
            script, settings=settings, guard=guard, root=root, timeout=_CATALOG_TIMEOUT
        )
        enabled = catalog.enabled()
        printer.say(f"pwsh {catalog.powershell_version}")
        printer.say(f"PSScriptAnalyzer {catalog.analyzer_version}")
        printer.say(f"repository {root}")
        if not enabled:
            raise BenchmarkError(f"no analyzer rule is enabled by {settings}")
        printer.say(f"enabled rules: {len(enabled)}")
        selected = _select(enabled, options.rules)
        if options.rules is not None:
            printer.say(f"rules in scope: {len(selected)}")
        printer.say(f"files to analyze: {len(paths)}")
        printer.say(f"random seed: {seed}")
        carried, skipped = _resume(options, enabled, printer)
        tasks = [
            (rule, run)
            for rule in selected
            if rule.name not in skipped
            for run in range(1, options.runs + 1)
        ]
        if not tasks:
            printer.say(
                "nothing to benchmark: every enabled rule already meets "
                f"--runs {options.runs} in {options.results_file}"
            )
            return 0
        random.Random(seed).shuffle(tasks)
        printer.say(f"total benchmark tasks: {len(tasks)}")
        started = time.monotonic()
        attempts = _measure(
            script, tasks, paths, settings, guard, root, options, printer
        )
        printer.say(
            f"benchmarking finished: total wall-clock {time.monotonic() - started:.1f}s"
        )
    return _report(attempts, carried, options, printer)


def _select(
    enabled: Sequence[engine.RuleInfo], names: tuple[str, ...] | None
) -> tuple[engine.RuleInfo, ...]:
    """Return the enabled rules ``names`` asks for, or all of them.

    Raises:
        BenchmarkError: When a name is not one of the enabled rules, which is a
            typo or a rule the bundled settings exclude, not an empty benchmark.
    """
    if names is None:
        return tuple(enabled)
    known = {rule.name for rule in enabled}
    unknown = [name for name in names if name not in known]
    if unknown:
        raise BenchmarkError(f"not an enabled rule: {', '.join(unknown)}")
    return tuple(rule for rule in enabled if rule.name in set(names))


def _paths(root: Path, options: Options, printer: Printer) -> tuple[Path, ...]:
    """Return the tracked PowerShell files that exist in the working tree.

    ``git ls-files`` reads the index, so a file deleted in the working tree is
    still named there. Such a path is skipped, and skipping it says so: the
    benchmark reports neither a file count nor a duration for a file the
    analyzer never saw.

    Raises:
        BenchmarkError: When git cannot list the checkout.
    """
    # WHY no deadline: --timeout bounds one rule's process, and a file listing
    # that borrowed it would fail a benchmark the rules still had time for.
    tree = Tree(root=root, environment=os.environ, timeout=None)
    try:
        tracked = tree.tracked("*.ps1")
    except TreeError as error:
        raise BenchmarkError(
            f"cannot list the tracked PowerShell files: {error}"
        ) from error
    present: list[Path] = []
    for relative in tracked:
        path = root / relative
        if path.is_file():
            present.append(path)
        else:
            printer.warn(
                f"skipping {relative}: tracked but absent from the working tree"
            )
    return tuple(present)


def _resume(
    options: Options, enabled: Sequence[engine.RuleInfo], printer: Printer
) -> tuple[tuple[RuleSummary, ...], frozenset[str]]:
    """Return the entries to carry over, and the rules the file already covers.

    A results file that cannot be read is a warning, not a stop: the file is a
    resume aid, and refusing to benchmark because a stale one is corrupt would
    leave the tool unable to replace it.
    """
    path = options.results_file
    if not options.skip_existing or not path.is_file():
        return (), frozenset()
    try:
        previous = aggregate.load_entries(path)
    except (aggregate.ResultError, ValueError, OSError) as error:
        printer.warn(f"cannot read {path} ({error}); every rule will be benchmarked")
        return (), frozenset()
    kept, dropped = aggregate.prune(previous, [rule.name for rule in enabled])
    for message in dropped:
        printer.say(message)
    covered = [entry for entry in kept if entry.runs >= options.runs]
    for entry in covered:
        printer.say(f"skipping {entry.rule_name} (already recorded: {entry.runs})")
    return kept, frozenset(entry.rule_name for entry in covered)


def _measure(
    script: Path,
    tasks: Sequence[tuple[engine.RuleInfo, int]],
    paths: Sequence[Path],
    settings: Path,
    guard: Path,
    root: Path,
    options: Options,
    printer: Printer,
) -> tuple[Attempt, ...]:
    """Run every task in order and return one attempt per task.

    A failed or timed-out task keeps a row carrying its reason, so the rule it
    names counts as unmeasured and never as a rule that finished in no time.
    """
    attempts: list[Attempt] = []
    started = time.monotonic()
    total = len(tasks)
    for index, (rule, run) in enumerate(tasks):
        percent = index / total * 100
        printer.say(
            f"[{index + 1}/{total} ({percent:.1f}%)] {rule.name} (run {run}/{options.runs})"
        )
        try:
            measured = engine.measure_rule(
                script,
                rule,
                paths=paths,
                settings=settings,
                guard=guard,
                root=root,
                run=run,
                timeout=options.timeout,
            )
        except engine.EngineError as error:
            attempts.append(
                Unmeasured(
                    rule_name=rule.name,
                    severity=rule.severity,
                    file_count=len(paths),
                    run=run,
                    message=str(error),
                )
            )
            printer.warn(f"{rule.name} run {run} unmeasured: {error}")
        else:
            attempts.append(measured)
            printer.say(
                f"  {measured.elapsed_ms} ms, {measured.diag_count} diagnostics"
            )
        if len(attempts) % _CHECKPOINT_EVERY == 0:
            _checkpoint(options.results_file, attempts)
            elapsed = round(time.monotonic() - started)
            printer.say(f"  [checkpoint saved: {len(attempts)} tasks in {elapsed}s]")
    _checkpoint(options.results_file, attempts)
    return tuple(attempts)


def _checkpoint(results_file: Path, attempts: Sequence[Attempt]) -> None:
    """Write the rows recorded so far beside the results file.

    Raises:
        OSError: When the checkpoint cannot be written. Losing the rows of a long
            run is the failure this file exists to prevent.
    """
    rows: list[JSON] = []
    for attempt in attempts:
        if isinstance(attempt, Measured):
            rows.append(
                {
                    "RuleName": attempt.rule_name,
                    "Severity": attempt.severity,
                    "FileCount": attempt.file_count,
                    "Run": attempt.run,
                    "ElapsedMs": attempt.elapsed_ms,
                    "DiagCount": attempt.diag_count,
                    "Timestamp": attempt.timestamp,
                }
            )
        else:
            rows.append(
                {
                    "RuleName": attempt.rule_name,
                    "Severity": attempt.severity,
                    "FileCount": attempt.file_count,
                    "Run": attempt.run,
                    "Error": attempt.message,
                }
            )
    jsonio.write_atomic(_raw_path(results_file), rows)


def _raw_path(results_file: Path) -> Path:
    """Return the checkpoint path that belongs to ``results_file``."""
    return results_file.with_name(f"{results_file.name}.raw")


def _report(
    attempts: Sequence[Attempt],
    carried: Sequence[RuleSummary],
    options: Options,
    printer: Printer,
) -> int:
    """Aggregate, merge, print the summaries, and write the results file.

    Raises:
        OSError: When the results file cannot be written, which is a finished
            benchmark whose record is lost.
    """
    summaries = aggregate.summarize(attempts)
    merged = aggregate.merge(summaries, carried)
    failed = sum(len(summary.failures) for summary in summaries)
    if failed:
        printer.warn(f"unmeasured runs: {failed}")
    ranked = _ranked(merged)
    _table("slowest rules by mean", ranked[:_TABLE_ROWS], printer)
    _table("fastest rules by mean", list(reversed(ranked[-_TABLE_ROWS:])), printer)
    unmeasured = [summary for summary in merged if summary.stats() is None]
    if unmeasured:
        printer.warn(f"unmeasured rules: {len(unmeasured)}")
        for summary in unmeasured:
            for failure in sorted(summary.failures, key=lambda item: item.run):
                printer.warn(
                    f"{summary.rule_name} run {failure.run}: {failure.message}"
                )
    if carried:
        printer.say(
            f"rules recorded in this run: {len(summaries)}; "
            f"carried from the results file: {len(merged) - len(summaries)}"
        )
    jsonio.write_atomic(options.results_file, [entry.to_entry() for entry in merged])
    printer.say(f"full results saved to: {options.results_file}")
    _raw_path(options.results_file).unlink(missing_ok=True)
    printer.done()
    return 0


def _ranked(summaries: Sequence[RuleSummary]) -> list[tuple[RuleSummary, RuleStats]]:
    """Return every measured rule with its numbers, slowest mean first."""
    pairs: list[tuple[RuleSummary, RuleStats]] = []
    for summary in summaries:
        stats = summary.stats()
        if stats is not None:
            pairs.append((summary, stats))
    return sorted(pairs, key=lambda pair: -pair[1].mean_ms)


def _table(
    title: str, ranked: Sequence[tuple[RuleSummary, RuleStats]], printer: Printer
) -> None:
    """Print one per-rule table under a section heading."""
    if not ranked:
        return
    rows = [
        (
            summary.rule_name,
            summary.severity,
            f"{stats.mean_ms:.1f}",
            f"{stats.min_ms:.1f}",
            f"{stats.max_ms:.1f}",
            f"{stats.stddev_ms:.1f}",
            f"{stats.median_ms:.1f}",
            f"{stats.mean_diag_count:.1f}",
        )
        for summary, stats in ranked
    ]
    widths = [
        max(len(_COLUMNS[index]), *(len(row[index]) for row in rows))
        for index in range(len(_COLUMNS))
    ]
    sys.stdout.write(output.format_section(title, paint=printer.palette) + "\n")
    for row in (_COLUMNS, *rows):
        cells = [
            cell.ljust(widths[index]) if index < 2 else cell.rjust(widths[index])
            for index, cell in enumerate(row)
        ]
        sys.stdout.write("  ".join(cells).rstrip() + "\n")
