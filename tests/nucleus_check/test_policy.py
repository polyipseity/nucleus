"""Tests for the policy engine the pattern-based steps share."""

import re
from collections.abc import Mapping
from pathlib import Path

import pytest

from nucleus.core.process import Completed
from nucleus.core.tree import split_lines
from nucleus_check.policy import (
    Annotation,
    Finding,
    Report,
    RuleReport,
    Suppressions,
    Tree,
    TreeError,
    collect,
    scan_target,
)

"""Public API of this test module (empty)."""
__all__ = ()


def _write(root: Path, name: str, text: str) -> None:
    """Write one text file under ``root``, creating its parent."""
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _tree(root: Path) -> Tree:
    """Return the tree a rule reads ``root`` through."""
    return Tree(root=root, environment={}, timeout=None)


def _finding(path: str, line: int | None, rule: str = "probe") -> Finding:
    """Return one finding for ``rule`` at ``path`` and ``line``."""
    return Finding(rule=rule, path=path, message="message", line=line)


def test_a_rule_that_matches_nothing_reports_nothing() -> None:
    """No match leaves both counts at zero, so the rule reads as a clean pass."""
    collected = collect("probe", ())

    assert collected.findings == ()
    assert collected.matched == 0
    assert collected.totals.reported == 0
    assert collected.passed


def test_a_suppressed_match_reports_nothing_but_still_counts(tmp_path: Path) -> None:
    """An accepted match is still a match, which keeps it apart from no match."""
    _write(tmp_path, "probe.sh", "# check-suppress:probe: method 1\nvalue\n")
    suppressions = Suppressions.read("probe", ("probe.sh",), tree=_tree(tmp_path))

    collected = collect("probe", (_finding("probe.sh", 1),), suppressions=suppressions)

    assert collected.findings == ()
    assert collected.passed
    assert collected.matched == 1
    assert collected.totals.suppressed == 1


def test_an_annotation_covers_only_the_line_it_sits_on(tmp_path: Path) -> None:
    """A finding one line below the annotation is outside a zero-line window."""
    _write(tmp_path, "probe.sh", "# check-suppress:probe\nvalue\n")
    suppressions = Suppressions.read("probe", ("probe.sh",), tree=_tree(tmp_path))

    own = collect("probe", (_finding("probe.sh", 1),), suppressions=suppressions)
    below = collect("probe", (_finding("probe.sh", 2),), suppressions=suppressions)

    assert own.findings == ()
    assert below.findings == (_finding("probe.sh", 2),)


def test_an_annotation_window_reaches_up_but_never_down(tmp_path: Path) -> None:
    """The window is the rule's own distance above the finding, not below it."""
    _write(tmp_path, "probe.sh", "value\n\n\n# check-suppress:probe\n")
    suppressions = Suppressions.read("probe", ("probe.sh",), tree=_tree(tmp_path))

    assert suppressions.covers("probe.sh", 4, window=3)
    assert not suppressions.covers("probe.sh", 3, window=2)
    assert not suppressions.covers("probe.sh", 1, window=10)


def test_a_file_level_finding_is_accepted_by_any_annotation_in_the_file(
    tmp_path: Path,
) -> None:
    """A whole-file finding has no line, so every annotation in the file covers it."""
    _write(tmp_path, "probe.sh", "value\n# check-suppress:probe\n")
    _write(tmp_path, "other.sh", "# check-suppress:probe\n")
    suppressions = Suppressions.read(
        "probe", ("probe.sh", "other.sh"), tree=_tree(tmp_path)
    )

    assert suppressions.covers("probe.sh", None)
    assert not suppressions.covers("other.sh", 3)


def test_annotations_match_the_literal_case_insensitively(tmp_path: Path) -> None:
    """The reader matches what ``grep -HnFi`` matched: the literal, any case."""
    _write(tmp_path, "probe.sh", "# CHECK-SUPPRESS:PROBE\n# check-suppress:other\n")
    suppressions = Suppressions.read("probe", ("probe.sh",), tree=_tree(tmp_path))

    assert suppressions.entries == frozenset({Annotation("probe.sh", 1)})
    assert suppressions.covers("probe.sh", 1)
    assert not suppressions.covers("probe.sh", 2)


def test_reading_annotations_from_an_unreadable_file_is_an_error(
    tmp_path: Path,
) -> None:
    """A file the reader cannot open fails, rather than reading as unannotated."""
    with pytest.raises(TreeError):
        Suppressions.read("probe", ("gone.sh",), tree=_tree(tmp_path))


def test_a_report_groups_findings_by_rule_in_collection_order() -> None:
    """The printed order is the declaration order, not the sorted rule name."""
    later = collect("zulu", (_finding("a.sh", 1, "zulu"),))
    earlier = collect("alpha", (_finding("b.sh", 2, "alpha"),))
    report = Report((later, earlier))

    assert [collected.rule for collected in report.rules] == ["zulu", "alpha"]
    assert [finding.rule for finding in report.findings()] == ["zulu", "alpha"]
    assert report.of("alpha") is earlier


def test_a_report_refuses_a_rule_that_never_ran() -> None:
    """A missing rule is a caller mistake, because an empty report reads as a pass."""
    with pytest.raises(KeyError):
        Report(()).of("probe")


def test_split_lines_keeps_an_unterminated_record_and_physical_breaks() -> None:
    """A last line without a newline is a record, and only a newline ends one."""
    assert split_lines("") == ()
    assert split_lines("one\n") == ("one",)
    assert split_lines("one\ntwo") == ("one", "two")
    assert split_lines("a\x0cb\u2028c") == ("a\x0cb\u2028c",)


def test_scan_target_excludes_vendored_secret_fixture_and_policy_files() -> None:
    """The shared exclusions hold before the extension rule is consulted."""
    extension = re.compile(r"\.(sh|ps1|py)$")

    assert scan_target("src/nucleus_utils/shell/one.sh", extension)
    assert not scan_target("vendor/one.sh", extension)
    assert not scan_target("src/secrets/one.sh", extension)
    assert not scan_target("tests/fixtures/one.sh", extension)
    assert not scan_target("src/nucleus_check/checks/repo_policy_pattern.py", extension)
    assert not scan_target("src/nucleus/one.nix", extension)


def test_tree_files_prunes_named_directories_and_filters_paths(tmp_path: Path) -> None:
    """The walk skips pruned names, non-matching names, and excluded paths."""
    _write(tmp_path, "src/nucleus/one.nix", "")
    _write(tmp_path, "src/nucleus/two.txt", "")
    _write(tmp_path, "src/nucleus/vendor/three.nix", "")
    _write(tmp_path, "src/.git/four.nix", "")
    tree = _tree(tmp_path)

    found = tree.files(
        ("src",),
        names=("*.nix",),
        exclude=("*/vendor/*",),
        prune=(".git",),
    )

    assert found == ("src/nucleus/one.nix",)


def test_tree_files_prunes_a_named_path_only_where_the_walk_spells_it(
    tmp_path: Path,
) -> None:
    """``prune_paths`` stops one subtree; a same-named directory deeper down stays."""
    _write(tmp_path, "vendor/one.nix", "")
    _write(tmp_path, "src/nucleus_macos/platform/vendor/two.nix", "")
    tree = _tree(tmp_path)

    found = tree.files((".",), names=("*.nix",), prune_paths=("./vendor",))

    assert found == ("./src/nucleus_macos/platform/vendor/two.nix",)


def test_tree_tracked_reads_the_index_and_reports_a_git_failure(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A git failure is a hard error, never an empty file list."""
    calls: list[tuple[str, ...]] = []

    def failing(
        argv: tuple[str, ...],
        **_options: Mapping[str, str] | Path | float | bool | None,
    ) -> Completed:
        """Record ``argv`` and answer as a git call outside a work tree would fail."""
        calls.append(argv)
        return Completed(
            argv=argv,
            returncode=128,
            stdout="",
            stderr="fatal: not a git repository\n",
        )

    monkeypatch.setattr("nucleus.core.process.run", failing)

    with pytest.raises(TreeError, match="not a git repository"):
        _tree(tmp_path).tracked()
    assert calls[0][-1] == "ls-files"


def test_tree_gitignored_passes_every_path_outside_a_work_tree(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """With no ignore state to query, the filter returns every path unchanged."""
    paths = ("one.sh", "two.sh")

    def outside(
        argv: tuple[str, ...],
        **_options: Mapping[str, str] | Path | float | bool | None,
    ) -> Completed:
        """Answer ``rev-parse`` false so the ignore filter has nothing to remove."""
        return Completed(
            argv=argv,
            returncode=0,
            stdout="false\n" if "rev-parse" in argv else "",
            stderr="",
        )

    monkeypatch.setattr("nucleus.core.process.run", outside)

    assert _tree(tmp_path).gitignored(paths) == paths


def test_tree_gitignored_subtracts_what_check_ignore_names(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Inside a work tree the ignored paths leave and the rest keep their order.

    ``Tree.gitignored`` filters a batch: the ignored paths are subtracted on exit 0
    and the batch passes through on exit 1, which is what git answers when
    nothing in the batch is ignored.
    """

    def ignore(result: int) -> object:
        """Return a git stand-in that reports ``result`` and names one ignored path."""

        def run(
            argv: tuple[str, ...],
            **_options: Mapping[str, str] | Path | float | bool | None,
        ) -> Completed:
            """Answer the work-tree probe, then the ignore query."""
            if "rev-parse" in argv:
                return Completed(argv=argv, returncode=0, stdout="true\n", stderr="")
            return Completed(
                argv=argv,
                returncode=result,
                stdout="result\n" if result == 0 else "",
                stderr="",
            )

        return run

    monkeypatch.setattr("nucleus.core.process.run", ignore(0))

    assert _tree(tmp_path).gitignored(("result", "one.sh")) == ("one.sh",)

    monkeypatch.setattr("nucleus.core.process.run", ignore(1))

    assert _tree(tmp_path).gitignored(("one.sh", "result")) == ("one.sh", "result")


def test_totals_count_the_matches_a_report_left_out() -> None:
    """A rule report exposes what it matched beside what it printed."""
    collected = RuleReport(rule="probe", findings=(), matched=3)

    assert collected.totals.reported == 0
    assert collected.totals.suppressed == 3
