"""Tests for the step bodies: what they run and what they report."""

import json
import os
import stat
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import TextIO, cast

import pytest

from nucleus.core import stream
from nucleus.core.platform_ import Host
from nucleus.core.process import Completed
from nucleus.core.steps import Mode, Step, skip_state
from nucleus_check import checks, registration
from nucleus_check.checks import code_formatting, powershell_lint
from tests.src.nucleus_check.checks._steps import completed, make_context, stub_run

"""Public API of this test module (empty)."""
__all__ = ()

"""The keyword options one recorded child was started with."""
type _Options = dict[str, Mapping[str, str] | Path | str | float | bool | None]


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

    ``stream.run`` is stubbed in these tests, so the executable only has to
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
        (root / "src" / "nucleus_vm" / name).mkdir(parents=True)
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
    _on_posix(monkeypatch)
    template = "src/nucleus_vm/macOS/packer.pkr.hcl"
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
        "check[01 Code formatting and linting]: Packer template validation passed.\n"
    )
    assert captured.err == ""


def test_step_01_formats_the_whole_tree_when_it_gets_no_paths(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A whole-tree run hands ``treefmt`` no arguments and validates every template."""
    _on_posix(monkeypatch)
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
    assert (
        "check[01 Code formatting and linting]: Packer template validation passed.\n"
        in captured.out
    )


def test_step_01_reports_no_template_in_scope_without_running_the_verb(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A scoped run with no template validates nothing and claims no validation."""
    _on_posix(monkeypatch)
    calls = stub_run(monkeypatch, completed())
    context = make_context(tmp_path, has_args=True)

    code = code_formatting.run(context, ("AGENTS.md",))

    captured = capsys.readouterr()
    assert code == 0
    assert calls == [("treefmt", "AGENTS.md")]
    assert captured.out == (
        "check[01 Code formatting and linting]: treefmt OK.\n"
        "check[01 Code formatting and linting]: 0 Packer templates in scope — check-packer not run.\n"
    )


def test_step_01_returns_the_formatters_code_and_stops_there(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A formatting failure fails the step and never reaches Packer."""
    _on_posix(monkeypatch)
    calls = stub_run(
        monkeypatch, completed(2, stderr="error: cannot format src/flake.nix\n")
    )
    context = make_context(tmp_path)

    code = code_formatting.run(context, ())

    captured = capsys.readouterr()
    assert code == 2
    assert len(calls) == 1
    assert captured.err == (
        "check[01 Code formatting and linting]: error: cannot format src/flake.nix\n"
        "check[01 Code formatting and linting]: error: treefmt failed with exit code 2\n"
    )


def test_step_01_returns_the_packer_code_and_reports_no_pass(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A validation failure fails the step and drops the passing line."""
    _on_posix(monkeypatch)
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
        "check[02 PowerShell syntax]: 0 PowerShell files in scope — syntax check not run.\n"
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
    calls = stub_run(monkeypatch, completed(stdout="[]"), completed(stdout="[]"))
    context = make_context(
        tmp_path, number=2, has_args=True, powershell_paths=("src/apply.ps1",)
    )

    code = powershell_lint.run(context, ("src/apply.ps1",))

    captured = capsys.readouterr()
    assert code == 0
    assert len(calls) == 2
    assert calls[0][:5] == ("pwsh", "-NoLogo", "-NoProfile", "-NonInteractive", "-File")
    parser = Path(calls[0][5])
    assert parser.name == powershell_lint._PARSER_NAME
    assert not parser.exists()
    assert calls[0][6:] == (str(script),)
    assert calls[1][6] == "-Settings"
    assert calls[1][7] == str(tmp_path / "scripts/check-PSScriptAnalyzerSettings.psd1")
    assert calls[1][-1] == str(script)
    assert captured.out == (
        "check[02 PowerShell syntax]: PowerShell syntax check passed for 1 files.\n"
        "pssa: []\n"
        "check[02 PowerShell syntax]: PowerShell analyzer pass passed for 1 files.\n"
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
    # WHY json.dumps: a Windows path in a hand-built JSON string is an invalid
    # escape, so the payload is composed by the encoder that escapes it.
    payload = json.dumps(
        [
            {
                "file": str(script),
                "line": 1,
                "column": 7,
                "message": "You must provide a value expression following the "
                "'..' operator.",
            }
        ]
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
        f"check[02 PowerShell syntax]: error: {script}:1:7: You must provide a value "
        "expression following the '..' operator.\n"
        "check[02 PowerShell syntax]: error: PowerShell syntax check failed.\n"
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
        "check[02 PowerShell syntax]: error: /repo/b.ps1:9:2: second",
        "check[02 PowerShell syntax]: error: /repo/a.ps1:4:1: first",
    ]


def test_step_02_keeps_a_suppression_annotation_out_of_the_report(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The parser reports exactly what ``pwsh`` found.

    The repository documents a suppression for the policy steps, not for the
    parser, so a real syntax error in a file that carries an annotation still
    fails the step.
    """
    script = tmp_path / "annotated.ps1"
    script.write_text(
        "# check-suppress:suppression_doc: fixture -- a real parse error follows\n"
        "$($_..Value)\n",
        encoding="utf-8",
    )
    payload = json.dumps(
        [
            {
                "file": str(script),
                "line": 2,
                "column": 7,
                "message": "Unexpected token 'Value' in expression or statement.",
            }
        ]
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
        completed(stdout="[]"),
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
        "--",
        "*.ps1",
        "*.ps1.in",
    )
    assert calls[1][-2:] == (str(tmp_path / "one.ps1"), str(tmp_path / "two.ps1"))
    assert captured.out == (
        "check[02 PowerShell syntax]: PowerShell syntax check passed for 2 files.\n"
        "pssa: []\n"
        "check[02 PowerShell syntax]: PowerShell analyzer pass passed for 2 files.\n"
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
        f"check[02 PowerShell syntax]: error: path not found: {tmp_path / 'gone.ps1'}\n"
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
    assert "cannot list the tracked files" in captured.err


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


def test_step_02_reports_an_analyzer_finding_and_fails(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A finding from the analyzer fails the step and is reported once."""
    script = tmp_path / "one.ps1"
    script.write_text("", encoding="utf-8")
    payload = json.dumps(
        [
            {
                "ScriptPath": str(script),
                "Line": 3,
                "Column": 1,
                "Severity": "Warning",
                "Message": "Use approved verbs",
            }
        ]
    )
    calls = stub_run(
        monkeypatch,
        completed(stdout="[]"),
        completed(stdout=payload),
    )
    context = make_context(
        tmp_path, number=2, has_args=True, powershell_paths=("one.ps1",)
    )

    code = powershell_lint.run(context, ("one.ps1",))

    captured = capsys.readouterr()
    assert code == 1
    assert len(calls) == 2
    assert "pssa.ps1" in calls[1][5]
    assert captured.err == (
        f"check[02 PowerShell syntax]: error: {script}:3:1: [Warning] Use approved verbs\n"
        "check[02 PowerShell syntax]: error: PowerShell lint check failed.\n"
    )


def test_step_02_reports_an_analyzer_that_could_not_run(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A worker that never analyzed fails the step with its own message."""
    (tmp_path / "one.ps1").write_text("", encoding="utf-8")
    stub_run(
        monkeypatch,
        completed(stdout="[]"),
        completed(1, stderr="pssa: error: PSScriptAnalyzer module is required\n"),
    )
    context = make_context(
        tmp_path, number=2, has_args=True, powershell_paths=("one.ps1",)
    )

    code = powershell_lint.run(context, ("one.ps1",))

    captured = capsys.readouterr()
    assert code == 1
    assert "PowerShell lint worker process failed with exit code 1." in captured.err
    assert "PSScriptAnalyzer module is required" in captured.err
    assert "PowerShell analyzer pass passed" not in captured.out


def test_step_01_runs_each_child_live_under_the_step_label(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Every formatter and Packer child streams live under the step's label."""
    _on_posix(monkeypatch)
    directories = _validated_directories()
    root = _packer_repository(tmp_path, monkeypatch)
    options: list[_Options] = []
    stub_run(monkeypatch, *_packer_results(directories), options=options)
    context = make_context(
        tmp_path, repo_root=root, has_args=True, packer_paths=("a.pkr.hcl",)
    )

    code_formatting.run(context, ("a.pkr.hcl",))

    label = "check[01 Code formatting and linting]"
    assert [option["display"] for option in options] == [stream.Display.LIVE] * (
        1 + 3 * directories
    )
    assert [option["label"] for option in options] == [label] * (1 + 3 * directories)


def test_step_02_hides_the_syntax_parser_and_streams_the_analyzer(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The JSON parser is a hidden protocol probe; the analyzer streams live."""
    (tmp_path / "one.ps1").write_text("", encoding="utf-8")
    options: list[_Options] = []
    stub_run(
        monkeypatch, completed(stdout="[]"), completed(stdout="[]"), options=options
    )
    context = make_context(
        tmp_path, number=2, has_args=True, powershell_paths=("one.ps1",)
    )

    powershell_lint.run(context, ("one.ps1",))

    assert options[0]["display"] == stream.Display.HIDDEN
    assert options[0]["label"] == "check[02 PowerShell syntax]"
    assert options[0]["reason"] == stream.HiddenReason.PROTOCOL
    assert options[1]["display"] == stream.Display.LIVE
    assert options[1]["label"] == "pssa"


def test_step_02_points_the_parser_at_the_checkout_that_holds_its_guard(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The parser resolves its guard from the checkout, not from a wheel's parent."""
    repo_root = tmp_path / "repo"
    guard = repo_root / "src" / "nucleus_utils" / "shell" / "pwsh-guard.ps1"
    guard.parent.mkdir(parents=True)
    guard.write_text("", encoding="utf-8")
    (repo_root / "one.ps1").write_text("", encoding="utf-8")
    options: list[_Options] = []
    stub_run(
        monkeypatch, completed(stdout="[]"), completed(stdout="[]"), options=options
    )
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
        / "nucleus_utils"
        / "shell"
        / "pwsh-guard.ps1"
    )
    assert resolved == guard
    assert resolved.is_file()


def test_the_embedding_parser_keeps_the_guard_and_json_contract() -> None:
    """The parser sources the checkout guard and prints one JSON array of errors."""
    script = powershell_lint._PARSER_SCRIPT

    assert (
        "(Join-Path $env:NUCLEUS_REPO_ROOT 'src/nucleus_utils/shell/pwsh-guard.ps1')"
        in script
    )
    assert "Assert-NucleusPowerShell -Minimum '7.0'" in script
    assert "[System.Management.Automation.Language.Parser]::ParseFile" in script
    assert "ConvertTo-Json -InputObject @($diagnostics) -Compress" in script


def test_step_02_reports_a_malformed_parser_entry(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A diagnostic entry missing a field is an error, not a dropped parse error."""
    (tmp_path / "one.ps1").write_text("", encoding="utf-8")
    stub_run(monkeypatch, completed(stdout='[{"file": "one.ps1"}]\n'))
    context = make_context(
        tmp_path, number=2, has_args=True, powershell_paths=("one.ps1",)
    )

    code = powershell_lint.run(context, ("one.ps1",))

    captured = capsys.readouterr()
    assert code == 1
    assert "returned a malformed diagnostic" in captured.err


def test_step_02_hands_both_phases_the_same_sorted_unique_paths(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The syntax and lint phases see one ordering rule, with no repeated path."""
    for name in ("a.ps1", "b.ps1"):
        (tmp_path / name).write_text("", encoding="utf-8")
    calls = stub_run(monkeypatch, completed(stdout="[]"), completed(stdout="[]"))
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
    """Steps 04 through 07 read their input; 08, 10, 15, 16, and 17 read the whole tree."""
    modes = {step.number: step.mode for step in checks.registered()}

    assert modes == {
        1: Mode.ANY,
        2: Mode.ANY,
        3: Mode.ANY,
        4: Mode.ANY,
        5: Mode.ANY,
        6: Mode.ANY,
        7: Mode.ANY,
        8: Mode.FULL,
        10: Mode.FULL,
        11: Mode.ANY,
        12: Mode.ANY,
        13: Mode.ANY,
        15: Mode.FULL,
        16: Mode.FULL,
        17: Mode.FULL,
    }


def test_the_table_declares_the_nix_prerequisite_for_the_flake_step() -> None:
    """Only 03 needs Nix, which Windows does not have; every other step needs none."""
    requires = {step.number: step.requires for step in checks.registered()}

    assert requires.pop(3) == ("nix",)
    assert set(requires.values()) == {()}


@pytest.mark.parametrize("number", (8, 15))
def test_a_scoped_run_skips_a_registry_step_that_reads_the_whole_tree(
    number: int,
) -> None:
    """Both registry steps declare ``full``, so a scoped run must not start them."""
    claim = next(step for step in checks.registered() if step.number == number)
    step = Step(number=claim.number, name=claim.name, mode=claim.mode, run=claim.run)

    assert skip_state(step, scoped=True) == "not applicable (mode: full)"
    assert skip_state(step, scoped=False) is None


# --- the Windows formatter table ---------------------------------------------

"""The Windows phases' argv builders, in the order the step runs them."""


def _windows_repository(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Write one file for every Windows phase and return the checkout root.

    ``_packer_repository`` supplies the lockfile, the VM directories, and a
    ``packer`` the lookup finds; this adds the shell, YAML, TOML, and workflow
    files the per-tool phases discover.
    """
    root = _packer_repository(tmp_path, monkeypatch)
    _write_file(root, "src/a.sh", ":\n")
    _write_file(root, "src/b.yml", "---\nroot:\n  child: 1\n")
    _write_file(root, "src/c.toml", "[a]\nb = 1\n")
    _write_file(root, "src/nucleus_vm/NixOS/one.pkr.hcl", "packer {}\n")
    _write_file(root, ".github/workflows/ci.yml", "name: ci\n")
    return root


def _write_file(root: Path, path: str, text: str) -> None:
    """Write ``text`` to ``path`` under ``root``, creating its directory."""
    target = root / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")


def _on_posix(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make the step take its treefmt path without patching the real platform."""
    monkeypatch.setattr(code_formatting, "_treefmt_host", lambda: True)


def _on_windows(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make the step take its Windows path without patching the real platform."""
    monkeypatch.setattr(code_formatting, "_treefmt_host", lambda: False)


"""How many per-tool children a Windows run starts before the Packer phase."""
_WINDOWS_TOOLS = 7


def _windows_results(directories: int) -> list[Completed]:
    """Return one success per child a passing Windows run starts."""
    packer = _packer_results(directories)[1:]
    return [completed() for _ in range(_WINDOWS_TOOLS)] + packer


@pytest.mark.parametrize(
    ("machine", "arch"),
    (
        ("AMD64", "x86_64-linux"),
        ("x86_64", "x86_64-linux"),
        ("ARM64", "aarch64-linux"),
        ("arm64", "aarch64-linux"),
        ("riscv64", None),
    ),
)
def test_the_nix_arch_reads_every_host_spelling(
    monkeypatch: pytest.MonkeyPatch, machine: str, arch: str | None
) -> None:
    """Windows spells the host arch ``AMD64`` and ``ARM64`` where POSIX has ``x86_64`` and ``arm64``."""
    monkeypatch.setattr(code_formatting.platform, "machine", lambda: machine)

    assert code_formatting._nix_arch() == arch


def test_step_01_on_windows_formats_each_tool_then_validates_the_templates(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Windows runs the same formatters treefmt owns on POSIX, one tool at a time."""
    root = _windows_repository(tmp_path, monkeypatch)
    _on_windows(monkeypatch)
    calls = stub_run(monkeypatch, *_windows_results(_validated_directories()))
    context = make_context(
        tmp_path,
        repo_root=root,
        cached_shell_paths=("./src/a.sh",),
        cached_yaml_paths=("./src/b.yml",),
    )

    code = code_formatting.run(context, ())

    captured = capsys.readouterr()
    assert code == 0
    assert calls[:_WINDOWS_TOOLS] == [
        ("shfmt", "-w", "./src/a.sh"),
        ("yamllint", "./src/b.yml"),
        ("taplo", "fmt", "./src/c.toml"),
        ("packer", "fmt", "./src/nucleus_vm/NixOS/one.pkr.hcl"),
        ("actionlint", ".github/workflows/ci.yml"),
        ("pinact", "run", "--fix=false", "--no-api", ".github/workflows/ci.yml"),
        ("zizmor", ".github/workflows/ci.yml"),
    ]
    assert "treefmt OK." not in captured.out
    assert captured.out.endswith(
        "check[01 Code formatting and linting]: Packer template validation passed.\n"
    )


def test_step_01_on_windows_stops_after_the_first_failing_tool(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A failing tool fails the step, names itself, and never reaches Packer."""
    root = _windows_repository(tmp_path, monkeypatch)
    _on_windows(monkeypatch)
    calls = stub_run(monkeypatch, completed(), completed(1, stdout="bad.yml:3:1\n"))
    context = make_context(
        tmp_path,
        repo_root=root,
        cached_shell_paths=("./src/a.sh",),
        cached_yaml_paths=("./src/b.yml",),
    )

    code = code_formatting.run(context, ())

    captured = capsys.readouterr()
    assert code == 1
    assert len(calls) == 2
    assert captured.out == "check[01 Code formatting and linting]: bad.yml:3:1\n"
    assert captured.err == (
        "check[01 Code formatting and linting]: error: yamllint found issues in YAML files.\n"
    )


def test_step_01_on_windows_names_every_empty_scope_in_a_scoped_run(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A scoped run with no formatter target reports each one, then runs nothing."""
    _on_windows(monkeypatch)
    calls = stub_run(monkeypatch)
    context = make_context(tmp_path, has_args=True)

    code = code_formatting.run(context, ("AGENTS.md",))

    captured = capsys.readouterr()
    assert code == 0
    assert calls == []
    assert captured.out == (
        "check[01 Code formatting and linting]: 0 shell files in scope — shfmt not run.\n"
        "check[01 Code formatting and linting]: 0 YAML files in scope — yamllint not run.\n"
        "check[01 Code formatting and linting]: 0 TOML files in scope — taplo not run.\n"
        "check[01 Code formatting and linting]: 0 Packer templates in scope — packer fmt not run.\n"
        "check[01 Code formatting and linting]: 0 workflow files in scope — actionlint not run.\n"
        "check[01 Code formatting and linting]: 0 workflow files in scope — pinact not run.\n"
        "check[01 Code formatting and linting]: 0 workflow files in scope — zizmor not run.\n"
        "check[01 Code formatting and linting]: 0 files in scope for every formatter and linter — nothing to check.\n"
        "check[01 Code formatting and linting]: 0 Packer templates in scope — check-packer not run.\n"
    )


def test_step_01_on_windows_hands_yamllint_a_repository_relative_target(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """An absolute path reaches yamllint relative, so ``.yamllint.yml`` ignores apply.

    A secrets file is dropped on the way.
    """
    root = tmp_path / "repo"
    _write_file(root, "src/bad.yml", "---\nroot:\n  child: 1\n")
    _write_file(root, "src/secrets/one.yml", "---\n")
    _on_windows(monkeypatch)
    calls = stub_run(monkeypatch, completed())
    context = make_context(
        tmp_path,
        repo_root=root,
        has_args=True,
        cached_yaml_paths=("src/secrets/one.yml", "src/bad.yml"),
    )

    code = code_formatting.run(
        context, (str(root / "src" / "bad.yml"), str(root / "src" / "secrets"))
    )

    capsys.readouterr()
    assert code == 0
    assert calls == [("yamllint", "src/bad.yml")]


def test_only_the_flake_step_declares_a_prerequisite() -> None:
    """Windows has no Nix, so the flake evaluation is the one step that skips."""
    claim = next(step for step in checks.registered() if step.number == 3)
    step = Step(
        number=claim.number,
        name=claim.name,
        mode=claim.mode,
        run=claim.run,
        requires=claim.requires,
    )

    assert step.requires == ("nix",)
    assert skip_state(step, scoped=False, unmet=lambda token: token == "nix") == (
        "not applicable (requires: nix)"
    )
    assert skip_state(step, scoped=False) is None


def test_the_nix_prerequisite_is_unmet_only_on_a_windows_host(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``prerequisite_unmet`` answers for the host, not for whatever is on PATH."""
    monkeypatch.setattr(registration, "current_host", lambda: Host.WINDOWS)
    assert registration.prerequisite_unmet("nix") is True
    assert registration.prerequisite_unmet("none") is False

    monkeypatch.setattr(registration, "current_host", lambda: Host.MACOS)
    assert registration.prerequisite_unmet("nix") is False


def test_stub_run_rejects_a_non_text_sink(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A stub child refuses to silently substitute stdout for a non-text sink."""
    calls = stub_run(monkeypatch, completed(stdout="line\n"))
    with pytest.raises(TypeError, match="out must be a real text sink"):
        stream.run(
            ("stub",),
            display=stream.Display.LIVE,
            label="check",
            out=cast("TextIO", object()),
        )
    assert calls == [("stub",)]
