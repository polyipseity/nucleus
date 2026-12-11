"""Per-rule aggregation, the resume merge, and the results file's entry shape.

Every attempted run reaches the report. A run that failed records why instead of
a duration, and a rule whose every run failed still gets an entry carrying
``Runs: 0`` and its failures, so an unmeasured rule reads as unmeasured instead
of vanishing from the table the tool exists to produce. The writer emits neither
duplicate entries nor rules the settings no longer enable; only a hand-edited
file can, and :func:`prune` drops both before the merge.
"""

import statistics
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import cast

from nucleus.core import jsonio
from nucleus.core.jsonio import JSON

"""Public API of this module."""
__all__ = (
    "Attempt",
    "Failure",
    "Measured",
    "RawRun",
    "ResultError",
    "RuleStats",
    "RuleSummary",
    "Unmeasured",
    "load_entries",
    "merge",
    "prune",
    "summarize",
)

"""How many decimal places every reported number keeps."""
_PLACES = 1


class ResultError(Exception):
    """A results file, or one of its entries, is outside the documented shape."""


@dataclass(frozen=True, slots=True)
class RawRun:
    """One measured run of one rule."""

    run: int
    elapsed_ms: float
    diag_count: int
    timestamp: str


@dataclass(frozen=True, slots=True)
class Failure:
    """One attempted run that recorded no measurement, and why."""

    run: int
    message: str


@dataclass(frozen=True, slots=True)
class Measured:
    """One run that measured one rule over the file list."""

    rule_name: str
    severity: str
    file_count: int
    run: int
    elapsed_ms: float
    diag_count: int
    timestamp: str


@dataclass(frozen=True, slots=True)
class Unmeasured:
    """One attempted run that produced no duration, and the reason it did not.

    WHY a row rather than a discarded attempt: the tool exists to find slow
    rules, so a run that never measured is the opposite of a fast one, and it
    has to be counted as absent rather than as zero.
    """

    rule_name: str
    severity: str
    file_count: int
    run: int
    message: str


type Attempt = Measured | Unmeasured

"""Public API of this type: one attempted run, measured or not."""


@dataclass(frozen=True, slots=True)
class RuleStats:
    """The numbers a rule's measured runs reduce to."""

    mean_ms: float
    min_ms: float
    max_ms: float
    stddev_ms: float
    median_ms: float
    mean_diag_count: float


@dataclass(frozen=True, slots=True)
class RuleSummary:
    """One rule's recorded rows, or its unmeasured state when every run failed."""

    rule_name: str
    severity: str
    file_count: int
    raw: tuple[RawRun, ...]
    failures: tuple[Failure, ...]

    @property
    def runs(self) -> int:
        """Return how many runs recorded a measurement."""
        return len(self.raw)

    def stats(self) -> RuleStats | None:
        """Return the aggregated numbers, or ``None`` when no run measured.

        WHY the unrounded mean feeds the variance: the recorded rows carry one
        decimal place already, and rounding the mean again before squaring the
        deviations moves the standard deviation without any measurement behind
        the change.
        """
        if not self.raw:
            return None
        elapsed = [run.elapsed_ms for run in self.raw]
        return RuleStats(
            mean_ms=_round(statistics.fmean(elapsed)),
            min_ms=_round(min(elapsed)),
            max_ms=_round(max(elapsed)),
            stddev_ms=_round(statistics.pstdev(elapsed)),
            median_ms=_round(statistics.median(elapsed)),
            mean_diag_count=_round(
                statistics.fmean([run.diag_count for run in self.raw])
            ),
        )

    def to_entry(self) -> dict[str, JSON]:
        """Return this rule's results-file entry, with one key per documented field.

        A rule with no measurement writes ``null`` for every timing field. The
        alternative, a zero, is the reading this bench must never produce.
        """
        stats = self.stats()
        return {
            "RuleName": self.rule_name,
            "Severity": self.severity,
            "FileCount": self.file_count,
            "Runs": self.runs,
            "MeanMs": None if stats is None else stats.mean_ms,
            "MinMs": None if stats is None else stats.min_ms,
            "MaxMs": None if stats is None else stats.max_ms,
            "StdDevMs": None if stats is None else stats.stddev_ms,
            "MedianMs": None if stats is None else stats.median_ms,
            "MeanDiagCount": None if stats is None else stats.mean_diag_count,
            "FailedRuns": len(self.failures),
            "Failures": [
                {"Run": failure.run, "Message": failure.message}
                for failure in sorted(self.failures, key=lambda failure: failure.run)
            ],
            "RawData": [
                {
                    "Run": run.run,
                    "ElapsedMs": run.elapsed_ms,
                    "DiagCount": run.diag_count,
                    "Timestamp": run.timestamp,
                }
                for run in sorted(self.raw, key=lambda run: run.run)
            ],
        }


def summarize(attempts: Sequence[Attempt]) -> tuple[RuleSummary, ...]:
    """Return one summary per rule ``attempts`` names, sorted by rule name.

    A rule keeps one entry whether its runs measured or failed: grouping by the
    rule each attempt names is what stops a failed rule from disappearing.
    """
    raw: dict[str, list[RawRun]] = {}
    failures: dict[str, list[Failure]] = {}
    shape: dict[str, tuple[str, int]] = {}
    for attempt in attempts:
        shape.setdefault(attempt.rule_name, (attempt.severity, attempt.file_count))
        if isinstance(attempt, Measured):
            raw.setdefault(attempt.rule_name, []).append(
                RawRun(
                    run=attempt.run,
                    elapsed_ms=attempt.elapsed_ms,
                    diag_count=attempt.diag_count,
                    timestamp=attempt.timestamp,
                )
            )
        else:
            failures.setdefault(attempt.rule_name, []).append(
                Failure(run=attempt.run, message=attempt.message)
            )
    return tuple(
        RuleSummary(
            rule_name=name,
            severity=shape[name][0],
            file_count=shape[name][1],
            raw=tuple(raw.get(name, ())),
            failures=tuple(failures.get(name, ())),
        )
        for name in sorted(shape)
    )


def load_entries(path: Path) -> tuple[RuleSummary, ...]:
    """Read the results file at ``path`` as rule summaries.

    Raises:
        ResultError: When the file is not a JSON array, or an entry is outside
            the documented shape.
    """
    name = str(path)
    document = jsonio.read(path)
    if not isinstance(document, list):
        raise ResultError(f"{name}: expected a JSON array of rule entries")
    return tuple(parse_entry(entry, path=name) for entry in document)


def parse_entry(entry: JSON, *, path: str) -> RuleSummary:
    """Return one results-file entry as a summary.

    ``Failures`` and ``FailedRuns`` are the fields a file written before the
    unmeasured row existed does not carry, and their absence means no failed run
    was recorded, not a malformed entry.

    Raises:
        ResultError: When the entry is not an object or a required field is
            missing or of the wrong type.
    """
    record = _object(entry, path=path)
    raw_data = _list(record, "RawData", path=path, required=True)
    failures = _list(record, "Failures", path=path, required=False)
    return RuleSummary(
        rule_name=_text(record, "RuleName", path=path),
        severity=_text(record, "Severity", path=path),
        file_count=_integer(record, "FileCount", path=path),
        raw=tuple(_raw_run(item, path=path) for item in raw_data),
        failures=tuple(_failure(item, path=path) for item in failures),
    )


def prune(
    previous: Sequence[RuleSummary], enabled: Sequence[str]
) -> tuple[tuple[RuleSummary, ...], tuple[str, ...]]:
    """Return the entries to carry, and one message per entry dropped.

    A duplicate name is kept once, at its first position, and a rule the
    settings no longer enable is dropped, because the merged file must describe
    the rules this run's settings select.
    """
    kept: list[RuleSummary] = []
    dropped: list[str] = []
    seen: set[str] = set()
    names = set(enabled)
    for entry in previous:
        if entry.rule_name in seen:
            dropped.append(f"dropping duplicate results entry for {entry.rule_name}")
            continue
        seen.add(entry.rule_name)
        if entry.rule_name not in names:
            dropped.append(
                f"dropping results for {entry.rule_name} (no longer enabled)"
            )
            continue
        kept.append(entry)
    return tuple(kept), tuple(dropped)


def merge(
    measured: Sequence[RuleSummary], carried: Sequence[RuleSummary]
) -> tuple[RuleSummary, ...]:
    """Return this run's summaries plus every carried rule they do not replace.

    The results file is a resume target, so it holds every rule it has recorded:
    a rule left out of this run keeps the rows already in the file, and a rule
    this run re-ran replaces its own entry.
    """
    replaced = {entry.rule_name for entry in measured}
    kept = [entry for entry in carried if entry.rule_name not in replaced]
    return tuple(sorted((*measured, *kept), key=lambda entry: entry.rule_name))


def _round(value: float) -> float:
    """Return ``value`` at the one decimal place every reported number keeps."""
    return round(value, _PLACES)


def _object(value: JSON, *, path: str) -> Mapping[str, JSON]:
    """Return ``value`` as a JSON object, or raise naming ``path``."""
    if not isinstance(value, Mapping):
        raise ResultError(f"{path}: expected a JSON object, found {value!r}")
    # WHY the cast: narrowing the recursive ``JSON`` alias's ``Mapping`` member
    # leaves its key type unresolved, so name the shape that ``isinstance``
    # just proved.
    return cast("Mapping[str, JSON]", value)


def _text(record: Mapping[str, JSON], key: str, *, path: str) -> str:
    """Return ``record[key]`` as a string, or raise naming ``path`` and ``key``."""
    value = record.get(key)
    if not isinstance(value, str):
        raise ResultError(f"{path}: '{key}' is not a string: {value!r}")
    return value


def _integer(record: Mapping[str, JSON], key: str, *, path: str) -> int:
    """Return ``record[key]`` as an integer, or raise naming ``path`` and ``key``."""
    value = record.get(key)
    if not isinstance(value, int) or isinstance(value, bool):
        raise ResultError(f"{path}: '{key}' is not an integer: {value!r}")
    return value


def _number(record: Mapping[str, JSON], key: str, *, path: str) -> float:
    """Return ``record[key]`` as a number, or raise naming ``path`` and ``key``."""
    value = record.get(key)
    if not isinstance(value, int | float) or isinstance(value, bool):
        raise ResultError(f"{path}: '{key}' is not a number: {value!r}")
    return float(value)


def _list(
    record: Mapping[str, JSON], key: str, *, path: str, required: bool
) -> Sequence[JSON]:
    """Return ``record[key]`` as a JSON array, or raise naming ``path`` and ``key``.

    ``required`` is false only for the fields a file written before the
    unmeasured row existed cannot carry.
    """
    if key not in record and not required:
        return ()
    value = record.get(key)
    if not isinstance(value, list):
        raise ResultError(f"{path}: '{key}' is not an array: {value!r}")
    return cast("Sequence[JSON]", value)


def _raw_run(value: JSON, *, path: str) -> RawRun:
    """Return one ``RawData`` element as a recorded run."""
    record = _object(value, path=path)
    return RawRun(
        run=_integer(record, "Run", path=path),
        elapsed_ms=_number(record, "ElapsedMs", path=path),
        diag_count=_integer(record, "DiagCount", path=path),
        timestamp=_text(record, "Timestamp", path=path),
    )


def _failure(value: JSON, *, path: str) -> Failure:
    """Return one ``Failures`` element as a recorded failure."""
    record = _object(value, path=path)
    return Failure(
        run=_integer(record, "Run", path=path),
        message=_text(record, "Message", path=path),
    )
