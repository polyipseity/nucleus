"""The command line and the written results file."""

import io
import json
from pathlib import Path

import pytest
from pssa_rule_benchmark import cli
from pssa_rule_benchmark.aggregate import Measured, Unmeasured

from nucleus.core import output
from nucleus.core.output import Printer

"""Public API of this test module (empty)."""
__all__ = ()


def _printer() -> Printer:
    """Return a printer that writes plain text into two in-memory streams."""
    return Printer(
        command="pssa-rule-benchmark",
        palette=output.Palette(stdout_enabled=False, stderr_enabled=False),
        stdout=io.StringIO(),
        stderr=io.StringIO(),
    )


def _options(tmp_path: Path) -> cli.Options:
    """Return one-run options writing into ``tmp_path``."""
    return cli.Options(
        runs=1,
        results_file=tmp_path / "results.json",
        skip_existing=False,
        rules=None,
        seed=7,
        timeout=600.0,
    )


def test_runs_below_one_is_refused() -> None:
    """A run count of zero would write a file no rule measured for."""
    with pytest.raises(SystemExit) as raised:
        cli._options(["--runs", "0"])
    assert raised.value.code == 2


def test_default_results_file_is_the_skill_copy() -> None:
    """The default target is the reference file the skill ships."""
    options = cli._options([])
    assert options.results_file.name == "pssa-rule-benchmark-results.json"
    assert options.results_file.parent.name == "pssa-rule-benchmark"


def test_unmeasured_rule_is_written_as_unmeasured(tmp_path: Path) -> None:
    """A rule whose run failed is written with nulls, never as a fast rule."""
    options = _options(tmp_path)
    attempts = (
        Unmeasured(
            rule_name="PSShouldProcess",
            severity="Warning",
            file_count=240,
            run=1,
            message="timed out after 600s",
        ),
    )
    assert cli._report(attempts, (), options, _printer()) == 0
    document = json.loads(options.results_file.read_text(encoding="utf-8"))
    (entry,) = document
    assert entry["RuleName"] == "PSShouldProcess"
    assert entry["Runs"] == 0
    assert entry["MeanMs"] is None
    assert entry["Failures"] == [{"Run": 1, "Message": "timed out after 600s"}]


def test_measured_rule_is_written_with_its_timing(tmp_path: Path) -> None:
    """A rule that measured keeps its run and every derived number."""
    options = _options(tmp_path)
    attempts = (
        Measured(
            rule_name="PSAlignAssignmentStatement",
            severity="Warning",
            file_count=240,
            run=1,
            elapsed_ms=233.1,
            diag_count=2,
            timestamp="2026-01-01T00:00:00.000000Z",
        ),
    )
    assert cli._report(attempts, (), options, _printer()) == 0
    document = json.loads(options.results_file.read_text(encoding="utf-8"))
    (entry,) = document
    assert entry["Runs"] == 1
    assert entry["MeanMs"] == 233.1
    assert entry["MeanDiagCount"] == 2.0
    assert entry["RawData"][0]["ElapsedMs"] == 233.1


def test_report_keeps_a_carried_rule(tmp_path: Path) -> None:
    """A carried entry reaches the written file beside this run's own rows."""
    options = _options(tmp_path)
    carried = cli.aggregate.summarize(
        [
            Measured(
                rule_name="Alpha",
                severity="Warning",
                file_count=240,
                run=1,
                elapsed_ms=100.0,
                diag_count=0,
                timestamp="2026-01-01T00:00:00.000000Z",
            )
        ]
    )
    attempts = (
        Measured(
            rule_name="Beta",
            severity="Warning",
            file_count=240,
            run=1,
            elapsed_ms=500.0,
            diag_count=0,
            timestamp="2026-01-01T00:00:00.000000Z",
        ),
    )
    assert cli._report(attempts, carried, options, _printer()) == 0
    document = json.loads(options.results_file.read_text(encoding="utf-8"))
    assert [entry["RuleName"] for entry in document] == ["Alpha", "Beta"]


def test_resume_skips_a_rule_that_already_meets_the_run_count(tmp_path: Path) -> None:
    """A rule the file already records enough times keeps its rows and is not re-run."""
    options = cli.Options(
        runs=1,
        results_file=tmp_path / "results.json",
        skip_existing=True,
        rules=None,
        seed=7,
        timeout=600.0,
    )
    options.results_file.write_text(
        json.dumps(
            [
                cli.aggregate.summarize(
                    [
                        Measured(
                            rule_name="Alpha",
                            severity="Warning",
                            file_count=240,
                            run=1,
                            elapsed_ms=100.0,
                            diag_count=0,
                            timestamp="2026-01-01T00:00:00.000000Z",
                        )
                    ]
                )[0].to_entry()
            ]
        ),
        encoding="utf-8",
    )
    rules = (cli.engine.RuleInfo(name="Alpha", severity="Warning"),)
    carried, skipped = cli._resume(options, rules, _printer())
    assert skipped == frozenset({"Alpha"})
    assert [entry.rule_name for entry in carried] == ["Alpha"]
