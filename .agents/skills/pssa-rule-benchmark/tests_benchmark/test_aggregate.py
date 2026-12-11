"""Aggregation and the resume merge: every rule keeps a row, measured or not."""

import json
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import cast

import pytest
from pssa_rule_benchmark.aggregate import (
    Measured,
    ResultError,
    Unmeasured,
    load_entries,
    merge,
    parse_entry,
    prune,
    summarize,
)

from nucleus.core.jsonio import JSON

"""Public API of this test module (empty)."""
__all__ = ()


def _measured(rule: str, run: int, elapsed: float, diagnostics: int = 0) -> Measured:
    """Return one measured attempt for ``rule``."""
    return Measured(
        rule_name=rule,
        severity="Warning",
        file_count=7,
        run=run,
        elapsed_ms=elapsed,
        diag_count=diagnostics,
        timestamp=f"2026-01-0{run}T00:00:00.000000Z",
    )


def test_one_row_reports_its_own_numbers() -> None:
    """A rule with a single run still carries that run's timing, not nothing."""
    (summary,) = summarize([_measured("Alpha", 1, 500.0)])
    stats = summary.stats()
    assert stats is not None
    assert summary.runs == 1
    assert stats.mean_ms == 500.0
    assert stats.median_ms == 500.0
    assert stats.stddev_ms == 0.0
    assert stats.min_ms == stats.max_ms == 500.0


def test_three_rows_report_mean_and_median() -> None:
    """Three runs reduce to the mean, the median, and the population deviation."""
    summary = summarize(
        [
            _measured("Alpha", 1, 100.0),
            _measured("Alpha", 2, 300.0),
            _measured("Alpha", 3, 200.0),
        ]
    )[0]
    stats = summary.stats()
    assert stats is not None
    assert summary.runs == 3
    assert stats.mean_ms == 200.0
    assert stats.median_ms == 200.0
    assert stats.stddev_ms == round((20000.0 / 3) ** 0.5, 1)


def test_two_rows_take_the_midpoint_median() -> None:
    """An even row count takes the mean of the two middle runs."""
    summary = summarize([_measured("Alpha", 1, 100.0), _measured("Alpha", 2, 301.0)])[0]
    stats = summary.stats()
    assert stats is not None
    assert stats.median_ms == 200.5


def test_unmeasured_run_is_counted_and_kept_out_of_the_numbers() -> None:
    """A failed run keeps its row, adds no duration, and never hides the real one."""
    summary = summarize(
        [
            _measured("Alpha", 1, 100.0),
            Unmeasured(
                rule_name="Alpha",
                severity="Warning",
                file_count=7,
                run=2,
                message="timed out after 600s",
            ),
        ]
    )[0]
    stats = summary.stats()
    assert stats is not None
    assert summary.runs == 1
    assert stats.mean_ms == 100.0
    assert [failure.message for failure in summary.failures] == ["timed out after 600s"]


def test_rule_with_no_measurement_is_written_as_unmeasured() -> None:
    """Every run failing writes nulls, because a zero would read as a fast rule."""
    (summary,) = summarize(
        [
            Unmeasured(
                rule_name="Alpha",
                severity="Error",
                file_count=7,
                run=1,
                message="pwsh exited with status 1",
            ),
            Unmeasured(
                rule_name="Alpha",
                severity="Error",
                file_count=7,
                run=2,
                message="timed out after 600s",
            ),
        ]
    )
    entry = summary.to_entry()
    assert entry["Runs"] == 0
    assert entry["FailedRuns"] == 2
    for field in ("MeanMs", "MinMs", "MaxMs", "StdDevMs", "MedianMs", "MeanDiagCount"):
        assert entry[field] is None
    assert entry["RawData"] == []
    assert [failure["Message"] for failure in _failures(entry)] == [
        "pwsh exited with status 1",
        "timed out after 600s",
    ]


def _failures(entry: Mapping[str, JSON]) -> list[Mapping[str, JSON]]:
    """Return the ``Failures`` array of a results entry as JSON objects."""
    value = entry["Failures"]
    assert isinstance(value, list)
    return [item for item in cast("Sequence[JSON]", value) if isinstance(item, Mapping)]


def test_entries_round_trip_through_the_file_shape() -> None:
    """A written entry parses back to the summary it came from."""
    summary = summarize([_measured("Alpha", 1, 100.0), _measured("Alpha", 2, 140.0)])[0]
    parsed = parse_entry(summary.to_entry(), path="results.json")
    assert parsed.rule_name == "Alpha"
    assert parsed.runs == 2
    assert parsed.raw[1].elapsed_ms == 140.0
    assert parsed.stats() == summary.stats()


def test_entries_without_a_failures_field_still_parse() -> None:
    """A file written before the unmeasured row existed carries no failed run."""
    entry = summarize([_measured("Alpha", 1, 100.0)])[0].to_entry()
    del entry["Failures"]
    del entry["FailedRuns"]
    assert parse_entry(entry, path="results.json").failures == ()


def test_stored_summary_is_recomputed_from_its_rows() -> None:
    """The rows are the record, so a stored mean that disagrees loses to them."""
    entry = summarize([_measured("Alpha", 1, 100.0)])[0].to_entry()
    entry["MeanMs"] = 999.0
    stats = parse_entry(entry, path="results.json").stats()
    assert stats is not None
    assert stats.mean_ms == 100.0


def test_entry_without_a_raw_data_array_is_refused() -> None:
    """An entry that carries no rows is a defect, not a rule with no runs."""
    entry = summarize([_measured("Alpha", 1, 100.0)])[0].to_entry()
    del entry["RawData"]
    with pytest.raises(ResultError, match="'RawData' is not an array"):
        parse_entry(entry, path="results.json")


def test_duplicate_and_retired_entries_are_dropped() -> None:
    """The merge input holds one row per enabled rule and nothing else."""
    previous = summarize(
        [_measured("Alpha", 1, 100.0), _measured("Alpha", 2, 120.0)]
    ) + summarize([_measured("Retired", 1, 900.0)])
    kept, dropped = prune(previous, ["Alpha"])
    assert [entry.rule_name for entry in kept] == ["Alpha"]
    assert len(dropped) == 1
    assert "no longer enabled" in dropped[0]


def test_duplicate_name_is_kept_once() -> None:
    """A hand-edited file that repeats a rule keeps the first row only."""
    first = summarize([_measured("Alpha", 1, 100.0)])[0]
    second = summarize([_measured("Alpha", 1, 700.0)])[0]
    kept, dropped = prune([first, second], ["Alpha"])
    assert [entry.rule_name for entry in kept] == ["Alpha"]
    assert kept[0].raw[0].elapsed_ms == 100.0
    assert "duplicate" in dropped[0]


def test_merge_keeps_carried_rules_and_replaces_rerun_ones() -> None:
    """A rule this run re-ran replaces itself; one it skipped keeps its rows."""
    measured = summarize([_measured("Beta", 1, 500.0)])
    carried = summarize(
        [_measured("Alpha", 1, 100.0), _measured("Alpha", 2, 140.0)]
    ) + summarize([_measured("Gamma", 1, 900.0)])
    merged = merge(measured, carried)
    assert [entry.rule_name for entry in merged] == ["Alpha", "Beta", "Gamma"]
    alpha = merged[0]
    assert alpha.runs == 2


def test_merge_drops_the_carried_row_of_a_rerun_rule() -> None:
    """Re-running a rule with one run leaves one row, not the old two."""
    carried = summarize([_measured("Alpha", 1, 100.0), _measured("Alpha", 2, 140.0)])
    merged = merge(summarize([_measured("Alpha", 1, 700.0)]), carried)
    assert merged[0].runs == 1
    assert merged[0].raw[0].elapsed_ms == 700.0


def test_load_entries_reads_a_written_file(tmp_path: Path) -> None:
    """A file written by a previous run loads as the summaries it holds."""
    path = tmp_path / "results.json"
    summary = summarize([_measured("Alpha", 1, 100.0)])
    path.write_text(json.dumps([summary[0].to_entry()]), encoding="utf-8")
    loaded = load_entries(path)
    assert [entry.rule_name for entry in loaded] == ["Alpha"]


def test_load_entries_refuses_a_document_that_is_not_an_array(
    tmp_path: Path,
) -> None:
    """An object where the file holds an array is an error naming the file."""
    path = tmp_path / "results.json"
    path.write_text('{"RuleName": "Alpha"}', encoding="utf-8")
    with pytest.raises(ResultError, match="expected a JSON array"):
        load_entries(path)
