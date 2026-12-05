"""Tests for the ported step bodies: what they run and what they report."""

import os
import re
import stat
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import cast

import pytest

from nucleus.core.process import Completed
from nucleus_check import checks
from nucleus_check.checks import code_formatting, powershell_lint
from nucleus_check.registration import Mode
from nucleus_check.steps import Step, skip_state
from tests.nucleus_check._steps import completed, make_context, stub_run

"""Public API of this test module (empty)."""
__all__ = ()

"""The keyword options one recorded child was started with."""
type _Options = dict[str, Mapping[str, str] | Path | float | bool | None]

"""The repository the step files live in."""
_REPO = Path(__file__).resolve().parents[2]

"""The Windows check step declarations, keyed by step number."""
_TWINS = {
    int(path.name[:2]): path
    for path in (_REPO / "src/scripts/checks/check-steps").glob("*.ps1")
}


def _validated_directories() -> int:
    """Return how many VM templates this platform validates."""
    return 3 if sys.platform == "darwin" else 2


def _packer_results(directories: int) -> list[Completed]:
    """Return one success per child a passing run starts.

    That is one formatter, one preflight init per directory, and then an init
    and a validate for each directory in turn.
    """
    return [completed() for _ in range(1 + 3 * directories)]


def _packer_repository(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Write the lockfile, the VM directories, and a ``packer`` the lookup finds.

    ``process.run`` is stubbed in these tests, so the executable only has to
    exist for ``shutil.which``; no test starts it.
    """
    root = tmp_path / "repo"
    lockfile = root / "src" / "lockfiles" / "lockfile.json"
    lockfile.parent.mkdir(parents=True)
    lockfile.write_text(
        '{"vm-setup": {"nixos-iso": {'
        '"aarch64-linux": {"digest": "sha256:aarch64"}, '
        '"x86_64-linux": {"digest": "sha256:x86_64"}}}}',
        encoding="utf-8",
    )
    for name in ("NixOS", "Windows", "macOS"):
        (root / "src" / "vms" / name).mkdir(parents=True)
    binary = tmp_path / "bin"
    binary.mkdir()
    packer = binary / "packer"
    packer.write_text("#!/bin/sh\n", encoding="utf-8")
    packer.chmod(packer.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setenv("PATH", f"{binary}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.delenv("SANDBOX_RUNTIME", raising=False)
    return root


@pytest.fixture(autouse=True)
def _plain_output(monkeypatch: pytest.MonkeyPatch) -> None:
    """Turn colour off so each assertion reads the line itself."""
    monkeypatch.setenv("NO_COLOR", "1")


def test_step_01_formats_the_caller_paths_then_validates_the_templates(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A scoped run formats the paths it was given and validates the VM templates."""
    template = "src/vms/macOS/packer.pkr.hcl"
    root = _packer_repository(tmp_path, monkeypatch)
    calls = stub_run(monkeypatch, *_packer_results(_validated_directories()))
    context = make_context(
        tmp_path, repo_root=root, has_args=True, packer_paths=(template,)
    )

    code = code_formatting.run(context, ("AGENTS.md", template))

    captured = capsys.readouterr()
    assert code == 0
    assert calls[0] == ("treefmt", "AGENTS.md", template)
    assert calls[1][1:] == ("init", ".")
    assert any(call[1] == "validate" for call in calls[1:])
    assert captured.out.endswith(
        "[step 01] check: Packer template validation passed.\n"
    )
    assert captured.err == ""


def test_step_01_formats_the_whole_tree_when_it_gets_no_paths(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A whole-tree run hands ``treefmt`` no arguments and validates every template."""
    root = _packer_repository(tmp_path, monkeypatch)
    calls = stub_run(monkeypatch, *_packer_results(_validated_directories()))
    context = make_context(tmp_path, repo_root=root)

    code = code_formatting.run(context, ())

    captured = capsys.readouterr()
    assert code == 0
    assert calls[0] == ("treefmt",)
    assert len([call for call in calls if call[1:2] == ("validate",)]) == (
        _validated_directories()
    )
    assert "check: Packer template validation passed.\n" in captured.out


def test_step_01_reports_no_template_in_scope_without_running_the_verb(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A scoped run with no template validates nothing and says so."""
    calls = stub_run(monkeypatch, completed())
    context = make_context(tmp_path, has_args=True)

    code = code_formatting.run(context, ("AGENTS.md",))

    captured = capsys.readouterr()
    assert code == 0
    assert calls == [("treefmt", "AGENTS.md")]
    assert captured.out == (
        "[step 01] check: treefmt OK.\n"
        "[step 01] check: 0 Packer templates in scope — check-packer not run.\n"
        "[step 01] check: Packer template validation passed.\n"
    )


def test_step_01_returns_the_formatters_code_and_stops_there(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A formatting failure fails the step and never reaches Packer."""
    calls = stub_run(
        monkeypatch, completed(2, stderr="error: cannot format src/flake.nix\n")
    )
    context = make_context(tmp_path)

    code = code_formatting.run(context, ())

    captured = capsys.readouterr()
    assert code == 2
    assert len(calls) == 1
    assert captured.err == (
        "[step 01] error: cannot format src/flake.nix\n"
        "[step 01] check: error: treefmt failed with exit code 2\n"
    )


def test_step_01_returns_the_packer_code_and_reports_no_pass(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A validation failure fails the step and drops the passing line."""
    directories = _validated_directories()
    root = _packer_repository(tmp_path, monkeypatch)
    results = _packer_results(directories)
    results[directories + 2] = completed(1, stderr="Error: template broken\n")
    calls = stub_run(monkeypatch, *results)
    context = make_context(
        tmp_path, repo_root=root, has_args=True, packer_paths=("a.pkr.hcl",)
    )

    code = code_formatting.run(context, ("a.pkr.hcl",))

    captured = capsys.readouterr()
    assert code == 1
    assert len(calls) == 1 + 3 * directories
    assert "Error: template broken" in captured.err
    assert "Packer validation failed with 1 error(s)" in captured.err
    assert "Packer template validation passed." not in captured.out


def test_step_02_checks_nothing_when_no_powershell_file_is_in_scope(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A scoped run with no ``.ps1`` starts no child, so no whole-tree fallback."""
    calls = stub_run(monkeypatch)
    context = make_context(tmp_path, number=2, has_args=True)

    code = powershell_lint.run(context, ("AGENTS.md",))

    captured = capsys.readouterr()
    assert code == 0
    assert calls == []
    assert captured.out == (
        "[step 02] check: 0 PowerShell files in scope — syntax check not run.\n"
    )


def test_step_02_parses_the_scoped_files_then_runs_the_analyzer(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The syntax child and the lint child both receive the resolved file list."""
    (tmp_path / "src").mkdir()
    script = tmp_path / "src" / "apply.ps1"
    script.write_text("Write-Output 'ok'\n", encoding="utf-8")
    calls = stub_run(monkeypatch, completed(stdout="[]"), completed())
    context = make_context(
        tmp_path, number=2, has_args=True, powershell_paths=("src/apply.ps1",)
    )

    code = powershell_lint.run(context, ("src/apply.ps1",))

    captured = capsys.readouterr()
    assert code == 0
    assert len(calls) == 2
    assert calls[0][:5] == ("pwsh", "-NoLogo", "-NoProfile", "-NonInteractive", "-File")
    assert calls[0][-1] == str(script)
    assert calls[1][6:8] == ("-OnlyStep", "PSSA")
    assert calls[1][-1] == str(script)
    assert captured.out == (
        "[step 02] check: PowerShell syntax check passed for 1 files.\n"
    )
    assert captured.err == ""


def test_step_02_reports_a_parse_error_and_skips_the_analyzer(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A syntax failure is reported once per diagnostic and ends the step."""
    script = tmp_path / "broken.ps1"
    script.write_text("$($_..Value)\n", encoding="utf-8")
    payload = (
        '[{"file":"' + str(script) + '","line":1,"column":7,'
        '"message":"You must provide a value expression following the \'..\' operator."}]'
    )
    calls = stub_run(monkeypatch, completed(stdout=payload))
    context = make_context(
        tmp_path, number=2, has_args=True, powershell_paths=("broken.ps1",)
    )

    code = powershell_lint.run(context, ("broken.ps1",))

    captured = capsys.readouterr()
    assert code == 1
    assert len(calls) == 1
    assert captured.err == (
        f"[step 02] check: error: {script}:1:7: You must provide a value "
        "expression following the '..' operator.\n"
        "[step 02] check: error: PowerShell syntax check failed.\n"
    )


def test_step_02_parses_the_files_in_sorted_order_and_keeps_their_findings(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The parser sees sorted paths and its own diagnostic order survives."""
    payload = (
        '[{"file":"/repo/b.ps1","line":9,"column":2,"message":"second"},'
        '{"file":"/repo/a.ps1","line":4,"column":1,"message":"first"}]'
    )
    calls = stub_run(monkeypatch, completed(stdout=payload))
    context = make_context(
        tmp_path, number=2, has_args=True, powershell_paths=("b.ps1", "a.ps1")
    )
    for name in ("a.ps1", "b.ps1"):
        (tmp_path / name).write_text("", encoding="utf-8")

    code = powershell_lint.run(context, ("b.ps1", "a.ps1"))

    captured = capsys.readouterr()
    assert code == 1
    assert calls[0][-2:] == (str(tmp_path / "a.ps1"), str(tmp_path / "b.ps1"))
    assert captured.err.splitlines()[:2] == [
        "[step 02] check: error: /repo/b.ps1:9:2: second",
        "[step 02] check: error: /repo/a.ps1:4:1: first",
    ]


def test_step_02_keeps_a_suppression_annotation_out_of_the_report(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A ``# check-suppress:`` comment stays source text, not a filter.

    The engine this step replaces read no suppression annotation: the repository
    documents a suppression for the policy steps, not for the parser. The port
    reports exactly what ``pwsh`` found, so a real syntax error in a file that
    carries an annotation still fails the step.
    """
    script = tmp_path / "annotated.ps1"
    script.write_text(
        "# check-suppress:suppression_doc: fixture -- a real parse error follows\n"
        "$($_..Value)\n",
        encoding="utf-8",
    )
    payload = (
        '[{"file":"' + str(script) + '","line":2,"column":7,'
        '"message":"Unexpected token \'Value\' in expression or statement."}]'
    )
    stub_run(monkeypatch, completed(stdout=payload))
    context = make_context(tmp_path, has_args=True, powershell_paths=("annotated.ps1",))

    code = powershell_lint.run(context, ("annotated.ps1",))

    captured = capsys.readouterr()
    assert code == 1
    assert "Unexpected token 'Value' in expression or statement." in captured.err


def test_step_02_lists_the_tracked_files_when_it_gets_no_paths(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A whole-tree run asks git for the tracked files and checks those."""
    (tmp_path / "one.ps1").write_text("", encoding="utf-8")
    (tmp_path / "two.ps1").write_text("", encoding="utf-8")
    calls = stub_run(
        monkeypatch,
        completed(stdout="one.ps1\ntwo.ps1\n"),
        completed(stdout="[]"),
        completed(),
    )
    context = make_context(tmp_path, number=2)

    code = powershell_lint.run(context, ())

    captured = capsys.readouterr()
    assert code == 0
    assert calls[0] == (
        "git",
        "-C",
        str(tmp_path),
        "ls-files",
        "*.ps1",
        ":(exclude)vendor/",
    )
    assert calls[1][-2:] == (str(tmp_path / "one.ps1"), str(tmp_path / "two.ps1"))
    assert captured.out == (
        "[step 02] check: PowerShell syntax check passed for 2 files.\n"
    )


def test_step_02_reports_a_path_that_does_not_exist(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A path the caller named but the checkout does not hold fails the step."""
    calls = stub_run(monkeypatch)
    context = make_context(
        tmp_path, number=2, has_args=True, powershell_paths=("gone.ps1",)
    )

    code = powershell_lint.run(context, ("gone.ps1",))

    captured = capsys.readouterr()
    assert code == 1
    assert calls == []
    assert captured.err == (
        f"[step 02] check: error: path not found: {tmp_path / 'gone.ps1'}\n"
    )


def test_step_02_reports_a_failed_git_listing_as_an_error(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A git failure is reported, never read as an empty file list."""
    calls = stub_run(
        monkeypatch, completed(128, stderr="fatal: not a git repository\n")
    )
    context = make_context(tmp_path, number=2)

    code = powershell_lint.run(context, ())

    captured = capsys.readouterr()
    assert code == 1
    assert len(calls) == 1
    assert "fatal: not a git repository" in captured.err
    assert "cannot list the tracked PowerShell files" in captured.err


def test_step_02_reports_a_malformed_parser_payload(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A payload outside the documented JSON shape is an error, not a pass."""
    (tmp_path / "one.ps1").write_text("", encoding="utf-8")
    stub_run(monkeypatch, completed(stdout='{"file": "one.ps1"}\n'))
    context = make_context(
        tmp_path, number=2, has_args=True, powershell_paths=("one.ps1",)
    )

    code = powershell_lint.run(context, ("one.ps1",))

    captured = capsys.readouterr()
    assert code == 1
    assert "returned no JSON array of diagnostics" in captured.err


def test_step_02_reports_a_failure_of_the_parser_itself(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A ``pwsh`` that cannot run the parser fails the step with its own words."""
    (tmp_path / "one.ps1").write_text("", encoding="utf-8")
    calls = stub_run(
        monkeypatch, completed(64, stderr="The argument '/x.ps1' is not recognized.\n")
    )
    context = make_context(
        tmp_path, number=2, has_args=True, powershell_paths=("one.ps1",)
    )

    code = powershell_lint.run(context, ("one.ps1",))

    captured = capsys.readouterr()
    assert code == 1
    assert len(calls) == 1
    assert "The argument '/x.ps1' is not recognized." in captured.err
    assert "PowerShell syntax check could not run" in captured.err


def test_step_02_returns_the_analyzers_code_and_forwards_its_findings(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The lint pass keeps the engine's report and decides the step's verdict."""
    (tmp_path / "one.ps1").write_text("", encoding="utf-8")
    calls = stub_run(
        monkeypatch,
        completed(stdout="[]"),
        completed(
            1,
            stderr="check-pwsh: error: /repo/one.ps1:3:1: [Warning] Use approved verbs\n",
        ),
    )
    context = make_context(
        tmp_path, number=2, has_args=True, powershell_paths=("one.ps1",)
    )

    code = powershell_lint.run(context, ("one.ps1",))

    captured = capsys.readouterr()
    assert code == 1
    assert len(calls) == 2
    assert "PSSA" in calls[1]
    assert captured.err == (
        "[step 02] check-pwsh: error: /repo/one.ps1:3:1: [Warning] Use approved verbs\n"
    )


def test_step_01_starts_each_child_in_its_own_process_group(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A deadline takes the formatter's and Packer's grandchildren with it."""
    directories = _validated_directories()
    root = _packer_repository(tmp_path, monkeypatch)
    options: list[_Options] = []
    stub_run(monkeypatch, *_packer_results(directories), options=options)
    context = make_context(
        tmp_path, repo_root=root, has_args=True, packer_paths=("a.pkr.hcl",)
    )

    code_formatting.run(context, ("a.pkr.hcl",))

    assert [option["new_session"] for option in options] == [True] * (
        1 + 3 * directories
    )


def test_step_02_starts_each_child_in_its_own_process_group(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A deadline takes the parser's and the analyzer's grandchildren with it."""
    (tmp_path / "one.ps1").write_text("", encoding="utf-8")
    options: list[_Options] = []
    stub_run(monkeypatch, completed(stdout="[]"), completed(), options=options)
    context = make_context(
        tmp_path, number=2, has_args=True, powershell_paths=("one.ps1",)
    )

    powershell_lint.run(context, ("one.ps1",))

    assert [option["new_session"] for option in options] == [True, True]


def test_step_02_points_the_parser_at_the_checkout_that_holds_its_guard(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The parser resolves its guard from the checkout, not from a wheel's parent."""
    repo_root = tmp_path / "repo"
    guard = repo_root / "src" / "scripts" / "lib" / "pwsh-guard.ps1"
    guard.parent.mkdir(parents=True)
    guard.write_text("", encoding="utf-8")
    (repo_root / "one.ps1").write_text("", encoding="utf-8")
    options: list[_Options] = []
    stub_run(monkeypatch, completed(stdout="[]"), completed(), options=options)
    context = make_context(
        tmp_path,
        number=2,
        repo_root=repo_root,
        has_args=True,
        powershell_paths=("one.ps1",),
    )

    powershell_lint.run(context, ("one.ps1",))

    # WHY the cast: the recorder keeps every option value in one union, so name
    # the shape the step's own ``env`` argument carries and check it at runtime.
    environment = cast("Mapping[str, str]", options[0]["env"])
    assert isinstance(environment, Mapping)
    resolved = (
        Path(environment["NUCLEUS_REPO_ROOT"])
        / "src"
        / "scripts"
        / "lib"
        / "pwsh-guard.ps1"
    )
    assert resolved == guard
    assert resolved.is_file()


def test_step_02_hands_both_phases_the_same_sorted_unique_paths(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The syntax and lint phases see one ordering rule, with no repeated path."""
    for name in ("a.ps1", "b.ps1"):
        (tmp_path / name).write_text("", encoding="utf-8")
    calls = stub_run(monkeypatch, completed(stdout="[]"), completed())
    context = make_context(
        tmp_path, number=2, has_args=True, powershell_paths=("b.ps1", "a.ps1", "a.ps1")
    )

    powershell_lint.run(context, ("b.ps1", "a.ps1", "a.ps1"))

    expected = (str(tmp_path / "a.ps1"), str(tmp_path / "b.ps1"))
    assert calls[0][-2:] == expected
    assert calls[1][-2:] == expected


def test_the_step_table_leaves_no_registration_loop_globals() -> None:
    """The table registers through a function, so its loop names stay local."""
    for name in ("_number", "_name", "_mode", "_run"):
        assert not hasattr(checks, name)


def test_the_table_declares_the_scope_each_step_runs_in() -> None:
    """05 and 07 read only what they are handed; 08, 10, and 15 read the whole tree."""
    modes = {step.number: step.mode for step in checks.registered()}

    assert modes == {
        1: Mode.ANY,
        2: Mode.ANY,
        3: Mode.ANY,
        5: Mode.ANY,
        7: Mode.ANY,
        8: Mode.FULL,
        10: Mode.FULL,
        11: Mode.ANY,
        12: Mode.ANY,
        13: Mode.ANY,
        15: Mode.FULL,
    }


def test_each_step_declares_the_mode_its_windows_twin_declares() -> None:
    """A step is one answer, not two: its twin must declare the same mode.

    The POSIX declaration used to carry the mode, and a shell suite compared it
    with the twin's ``-Mode``. The Python table carries it now, so the same
    comparison runs over this table instead. A step with no Windows twin, such
    as the Nix flake evaluation, has nothing to compare and is skipped.
    """
    assert _TWINS
    compared = 0
    for step in checks.registered():
        twin = _TWINS.get(step.number)
        if twin is None:
            continue
        declared = re.search(r"-Mode (\w+)", twin.read_text(encoding="utf-8"))
        assert declared is not None, twin
        assert declared.group(1) == step.mode.value, twin
        compared += 1
    assert compared


@pytest.mark.parametrize("number", (8, 15))
def test_a_scoped_run_skips_a_registry_step_that_reads_the_whole_tree(
    number: int,
) -> None:
    """Both registry steps declare ``full``, so a scoped run must not start them."""
    claim = next(step for step in checks.registered() if step.number == number)
    step = Step(number=claim.number, name=claim.name, mode=claim.mode, run=claim.run)

    assert skip_state(step, scoped=True) == "not applicable (mode: full)"
    assert skip_state(step, scoped=False) is None
