"""Behavioural tests for the shared PSScriptAnalyzer driver."""

import os
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

import pytest

from nucleus.core import process, pssa, stream
from nucleus.core.process import Completed

"""Public API of this test module (empty)."""
__all__ = ()


@dataclass(frozen=True, slots=True)
class _Context:
    """The child settings ``analyse`` and the selectors read, over one root."""

    repo_root: Path
    label: str = "pssa"

    def environment(self) -> Mapping[str, str]:
        """Return this process's environment with the checkout named."""
        environment = dict(os.environ)
        environment["NUCLEUS_REPO_ROOT"] = str(self.repo_root)
        return environment

    def remaining(self) -> None:
        """Return no deadline, as a run without a time limit does."""
        return


def _stub_run(
    monkeypatch: pytest.MonkeyPatch, *results: Completed
) -> list[tuple[str, ...]]:
    """Replace ``stream.run`` with a recorder that replays ``results`` in order."""
    calls: list[tuple[str, ...]] = []
    queue = list(results)

    def fake_run(
        argv: Sequence[str],
        **_options: Mapping[str, str] | Path | float | bool | None,
    ) -> Completed:
        """Record ``argv`` and return the next prepared result."""
        recorded = tuple(argv)
        calls.append(recorded)
        result = queue.pop(0)
        return Completed(
            argv=recorded,
            returncode=result.returncode,
            stdout=result.stdout,
            stderr=result.stderr,
        )

    monkeypatch.setattr(process, "run", fake_run)
    monkeypatch.setattr(stream, "run", fake_run)
    return calls


def test_tracked_paths_lists_the_tracked_powershell_files(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The tracked list is ``git ls-files`` with the PowerShell pathspec."""
    calls = _stub_run(
        monkeypatch,
        Completed(argv=(), returncode=0, stdout="src/a.ps1\nsrc/b.ps1\n", stderr=""),
    )

    assert pssa.tracked_paths(_Context(tmp_path)) == ("src/a.ps1", "src/b.ps1")
    assert calls == [
        ("git", "-C", str(tmp_path), "ls-files", "--", "*.ps1", "*.ps1.in")
    ]


def test_tracked_paths_reports_a_git_failure(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A failed listing is an error naming git's own message."""
    _stub_run(
        monkeypatch,
        Completed(
            argv=(), returncode=128, stdout="", stderr="fatal: not a git repository\n"
        ),
    )

    with pytest.raises(pssa.PssaError, match="cannot list the tracked files"):
        pssa.tracked_paths(_Context(tmp_path))


def test_resolve_paths_uses_the_checkout_for_a_relative_path(tmp_path: Path) -> None:
    """A relative path resolves against the checkout, not the process directory."""
    (tmp_path / "one.ps1").write_text("", encoding="utf-8")

    assert pssa.resolve_paths(_Context(tmp_path), ("one.ps1",)) == (
        tmp_path / "one.ps1",
    )


def test_resolve_paths_keeps_an_absolute_path(tmp_path: Path) -> None:
    """An absolute path passes through unchanged."""
    script = tmp_path / "outside.ps1"
    script.write_text("", encoding="utf-8")

    assert pssa.resolve_paths(_Context(tmp_path / "root"), (str(script),)) == (script,)


def test_resolve_paths_names_every_missing_path(tmp_path: Path) -> None:
    """A path the checkout does not hold fails, naming every missing one."""
    missing = tmp_path / "gone.ps1"

    with pytest.raises(pssa.PssaError) as raised:
        pssa.resolve_paths(_Context(tmp_path), ("gone.ps1", "also-gone.ps1"))

    assert str(missing) in str(raised.value)
    assert str(tmp_path / "also-gone.ps1") in str(raised.value)


def test_worker_count_keeps_up_to_eight_files_in_one_process(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The 8-file step keeps a small scoped run on the single-process path."""
    monkeypatch.setattr(os, "process_cpu_count", lambda: 10)

    assert [pssa._worker_count(total) for total in range(1, 9)] == [1] * 8


def test_worker_count_splits_past_eight_files_and_caps_at_four(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Each extra worker takes eight more files, and four is the wall-clock minimum."""
    monkeypatch.setattr(os, "process_cpu_count", lambda: 10)

    assert pssa._worker_count(9) == 2
    assert pssa._worker_count(17) == 3
    assert pssa._worker_count(25) == 4
    assert pssa._worker_count(240) == 4


def test_worker_count_follows_a_smaller_processor_count(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A host with two processors never starts more than two workers."""
    monkeypatch.setattr(os, "process_cpu_count", lambda: 2)

    assert pssa._worker_count(240) == 2


def test_worker_count_fails_when_the_processor_count_is_unknown(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An unreadable processor count fails instead of guessing a split."""
    monkeypatch.setattr(os, "process_cpu_count", lambda: None)

    with pytest.raises(pssa.PssaError, match="processor count"):
        pssa._worker_count(240)


def test_analyse_splits_the_sorted_files_round_robin(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Nine files become two slices, taken alternately from one sorted list."""
    seen: list[tuple[str, ...]] = []

    def fake_slice(
        _context: _Context,
        _settings: Path,
        targets: Sequence[pssa._Target],
        _engine: Path,
    ) -> tuple[pssa.Diagnostic, ...]:
        """Record the slice and answer with no findings."""
        seen.append(tuple(target.analyzed.name for target in targets))
        return ()

    monkeypatch.setattr(pssa, "_run_slice", fake_slice)
    files = tuple(tmp_path / f"f{index:02}.ps1" for index in range(9))

    assert pssa.analyse(_Context(tmp_path), files, settings=tmp_path / "s.psd1") == ()
    assert set(seen) == {
        ("f00.ps1", "f02.ps1", "f04.ps1", "f06.ps1", "f08.ps1"),
        ("f01.ps1", "f03.ps1", "f05.ps1", "f07.ps1"),
    }


def test_analyse_deduplicates_and_sorts_before_the_split(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A repeated or out-of-order path reaches the engine once, in one order."""
    seen: list[tuple[Path, ...]] = []

    def fake_slice(
        _context: _Context,
        _settings: Path,
        targets: Sequence[pssa._Target],
        _engine: Path,
    ) -> tuple[pssa.Diagnostic, ...]:
        """Record the slice and answer with no findings."""
        seen.append(tuple(target.analyzed for target in targets))
        return ()

    monkeypatch.setattr(pssa, "_run_slice", fake_slice)
    first = tmp_path / "a.ps1"
    second = tmp_path / "b.ps1"

    pssa.analyse(
        _Context(tmp_path), (second, first, second), settings=tmp_path / "s.psd1"
    )

    assert seen == [(first, second)]


def test_analyse_sorts_the_merged_findings(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Findings come back in path, line, column, severity, and message order."""
    first = pssa.Diagnostic("/b.ps1", 9, 2, "Warning", "later")
    second = pssa.Diagnostic("/a.ps1", 4, 1, "Warning", "first")

    def fake_slice(
        _context: _Context,
        _settings: Path,
        _targets: Sequence[pssa._Target],
        _engine: Path,
    ) -> tuple[pssa.Diagnostic, ...]:
        """Answer with the two findings in the reverse of their report order."""
        return (first, second)

    monkeypatch.setattr(pssa, "_run_slice", fake_slice)

    assert pssa.analyse(
        _Context(tmp_path), (tmp_path / "a.ps1",), settings=tmp_path / "s.psd1"
    ) == (second, first)


def test_analyse_raises_when_a_worker_exits_non_zero(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A failed worker keeps the message it wrote, never a clean slice."""
    _stub_run(
        monkeypatch,
        Completed(
            argv=(),
            returncode=1,
            stdout="",
            stderr="pssa: error: PSScriptAnalyzer module is required\n",
        ),
    )

    with pytest.raises(pssa.PssaError) as raised:
        pssa.analyse(
            _Context(tmp_path), (tmp_path / "a.ps1",), settings=tmp_path / "s.psd1"
        )

    assert "failed with exit code 1" in str(raised.value)
    assert "PSScriptAnalyzer module is required" in str(raised.value)


def test_analyse_raises_when_a_worker_prints_nothing(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """An empty stdout is not an empty finding list."""
    _stub_run(monkeypatch, Completed(argv=(), returncode=0, stdout="  ", stderr=""))

    with pytest.raises(pssa.PssaError, match="no diagnostics payload"):
        pssa.analyse(
            _Context(tmp_path), (tmp_path / "a.ps1",), settings=tmp_path / "s.psd1"
        )


def test_analyse_raises_on_a_single_json_object(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The contract is one array, so a bare object is malformed."""
    _stub_run(
        monkeypatch,
        Completed(
            argv=(),
            returncode=0,
            stdout='{"ScriptPath":"a.ps1","Line":1,"Column":1,"Severity":"Warning","Message":"x"}',
            stderr="",
        ),
    )

    with pytest.raises(pssa.PssaError, match="no JSON array"):
        pssa.analyse(
            _Context(tmp_path), (tmp_path / "a.ps1",), settings=tmp_path / "s.psd1"
        )


def test_analyse_raises_on_a_malformed_entry(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """An entry missing a documented field is an error, not a dropped finding."""
    _stub_run(
        monkeypatch,
        Completed(
            argv=(),
            returncode=0,
            stdout='[{"ScriptPath":"a.ps1","Line":1,"Column":1,"Severity":"Warning"}]',
            stderr="",
        ),
    )

    with pytest.raises(pssa.PssaError, match="malformed diagnostic"):
        pssa.analyse(
            _Context(tmp_path), (tmp_path / "a.ps1",), settings=tmp_path / "s.psd1"
        )


def test_the_engine_is_written_for_the_run_and_removed_afterwards(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The engine exists as a real file while a worker runs, and as nothing after."""
    written: list[Path] = []
    contents: list[str] = []

    def fake_run(
        argv: Sequence[str], **_options: Mapping[str, str] | Path | float | bool | None
    ) -> Completed:
        """Read the engine the driver just generated and answer with no findings."""
        engine = Path(argv[5])
        written.append(engine)
        contents.append(engine.read_text(encoding="utf-8"))
        return Completed(argv=tuple(argv), returncode=0, stdout="[]", stderr="")

    monkeypatch.setattr(stream, "run", fake_run)

    pssa.analyse(
        _Context(tmp_path), (tmp_path / "a.ps1",), settings=tmp_path / "s.psd1"
    )

    assert len(written) == 1
    assert written[0].name == pssa._ENGINE_NAME
    assert "Invoke-ScriptAnalyzer" in contents[0]
    assert not written[0].exists()
    assert tmp_path not in written[0].parents


def test_a_failed_engine_write_is_an_analyzer_error(tmp_path: Path) -> None:
    """A directory that cannot take the engine is reported, never raised raw."""
    with pytest.raises(pssa.PssaError, match="cannot write the analyzer engine"):
        pssa._engine(tmp_path / "gone")


def test_the_tree_holds_no_engine_script() -> None:
    """The engine is module text, so no ``scripts`` directory sits beside it."""
    assert not (
        Path(__file__).resolve().parents[4] / "src/nucleus/core/scripts"
    ).exists()


def test_analyse_stages_a_template_under_a_ps1_name(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A template reaches the engine as a ``.ps1`` copy that still names the template.

    ``Invoke-ScriptAnalyzer`` answers an empty result for a path it does not read
    as a script, so the driver is what keeps the template analyzed at all.
    """
    seen: list[tuple[pssa._Target, ...]] = []
    contents: list[str] = []

    def fake_slice(
        _context: _Context,
        _settings: Path,
        targets: Sequence[pssa._Target],
        _engine: Path,
    ) -> tuple[pssa.Diagnostic, ...]:
        """Record each target and the bytes the engine would have read."""
        seen.append(tuple(targets))
        contents.extend(
            target.analyzed.read_text(encoding="utf-8") for target in targets
        )
        return ()

    monkeypatch.setattr(pssa, "_run_slice", fake_slice)
    template = tmp_path / "profile.ps1.in"
    template.write_text("Write-Output hi\n", encoding="utf-8")

    pssa.analyse(_Context(tmp_path), (template,), settings=tmp_path / "s.psd1")

    (target,) = seen[0]
    assert target.reported == template
    assert target.analyzed.name == "profile.ps1"
    assert target.analyzed.suffix == ".ps1"
    assert contents == ["Write-Output hi\n"]
    assert not target.analyzed.exists()


def test_analyse_reports_a_finding_for_a_path_it_was_not_given(
    tmp_path: Path,
) -> None:
    """A finding attributed to no target is an error, never a silent drop."""
    targets = (pssa._Target(analyzed=tmp_path / "a.ps1", reported=tmp_path / "a.ps1"),)
    stray = pssa.Diagnostic("/elsewhere.ps1", 1, 1, "Warning", "stray")

    with pytest.raises(pssa.PssaError, match="a path it was not given"):
        pssa._attribute(targets, (stray,))


def test_the_engine_finds_a_template_finding_and_names_the_template(
    tmp_path: Path,
) -> None:
    """A ``.ps1.in`` file is analyzed, and the finding names the template."""
    repository = Path(__file__).resolve().parents[3]
    settings = tmp_path / "settings.psd1"
    settings.write_text(
        "@{\n"
        "  Severity = @('Warning')\n"
        "  ExcludeRules = @(\n"
        "    'PSAvoidUsingCmdletAliases'\n"
        "    'PSUseCmdletCorrectly'\n"
        "    'PSShouldProcess'\n"
        "    'PSUseBOMForUnicodeEncodedFile'\n"
        "  )\n"
        "}\n",
        encoding="utf-8",
    )
    template = tmp_path / "bad.ps1.in"
    template.write_text("function Bad { Write-Host hi }\n", encoding="utf-8")

    found = pssa.analyse(_Context(repository), (template,), settings=settings)

    assert len(found) == 1
    assert found[0].script_path == str(template)
    assert "Write-Host" in found[0].message


def test_the_engine_finds_a_real_analyzer_finding(tmp_path: Path) -> None:
    """The engine reports a Write-Host finding, and stops once the call is gone."""
    repository = Path(__file__).resolve().parents[3]
    settings = tmp_path / "settings.psd1"
    settings.write_text(
        "@{\n"
        "  Severity = @('Warning')\n"
        "  ExcludeRules = @(\n"
        "    'PSAvoidUsingCmdletAliases'\n"
        "    'PSUseCmdletCorrectly'\n"
        "    'PSShouldProcess'\n"
        "    'PSUseBOMForUnicodeEncodedFile'\n"
        "  )\n"
        "}\n",
        encoding="utf-8",
    )
    script = tmp_path / "bad.ps1"
    script.write_text("function Bad { Write-Host hi }\n", encoding="utf-8")

    found = pssa.analyse(_Context(repository), (script,), settings=settings)

    assert len(found) == 1
    assert found[0].script_path == str(script)
    assert found[0].severity == "Warning"
    assert "Write-Host" in found[0].message

    script.write_text("function Bad { Write-Output hi }\n", encoding="utf-8")

    assert pssa.analyse(_Context(repository), (script,), settings=settings) == ()
