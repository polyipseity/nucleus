"""Tests for the prepared run, the deadline, and one run's dispatch and report."""

import sys
from collections.abc import Mapping, Sequence
from pathlib import Path

import pytest

from nucleus.core import stream
from nucleus.core.process import Completed
from nucleus.core.steps import Mode, Status, Step
from nucleus.core.steps.execute import effective_timeout
from nucleus.core.steps.files import nix_config
from nucleus_test import runner
from nucleus_test.registration import RunContext

"""Public API of this test module (empty)."""
__all__ = ()


def _write(root: Path, name: str, text: str = "") -> None:
    """Write one text file under ``root``, creating its parent."""
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _completed(returncode: int = 0, stdout: str = "", stderr: str = "") -> Completed:
    """Return a finished child the way ``stream.run`` reports one."""
    return Completed(argv=(), returncode=returncode, stdout=stdout, stderr=stderr)


def _git(monkeypatch: pytest.MonkeyPatch, ignored: tuple[str, ...] = ()) -> None:
    """Answer the git queries the prepared file list makes."""

    def fake_run(
        argv: tuple[str, ...],
        **_options: Mapping[str, str] | Path | float | bool | None,
    ) -> Completed:
        """Answer one git query by the subcommand it asks for."""
        if "rev-parse" in argv:
            return _completed(stdout="true\n")
        if "check-ignore" in argv:
            queried = argv[argv.index("--") + 1 :]
            flagged = tuple(path for path in queried if path in ignored)
            return _completed(
                returncode=0 if flagged else 1,
                stdout="".join(f"{path}\n" for path in flagged),
            )
        return _completed()

    monkeypatch.setattr(stream, "run", fake_run)


def _step(
    number: int,
    step_id: str,
    code: int = 0,
    *,
    name: str = "Step",
    mode: Mode = Mode.ANY,
    requires: tuple[str, ...] = (),
    tools: tuple[str, ...] = (),
) -> Step[RunContext]:
    """Return a fixture step whose body returns ``code`` without side effects."""
    return Step(
        number=number,
        name=name,
        run=lambda _context, _paths: code,
        id=step_id,
        mode=mode,
        requires=requires,
        tools=tools,
    )


def _files(tmp_path: Path) -> runner.Files:
    """Return a prepared run whose scratch directory sits under ``tmp_path``."""
    wave = tmp_path / "wave"
    wave.mkdir()
    return runner.Files(wave=wave, nix_config="", nix_files=())


def _options(
    *, only: tuple[str, ...] | None = None, fail_fast: bool = True, quiet: bool = False
) -> runner.Options:
    """Return the runner arguments a test passes to ``run``."""
    return runner.Options(
        only=only,
        quiet=quiet,
        fail_fast=fail_fast,
        timeout=60,
    )


@pytest.mark.parametrize(
    ("base", "multiplier", "expected"),
    [(None, 3.0, None), (60, 1.0, 60), (60, 2.0, 120), (1, 0.1, 1), (0, 3.0, 0)],
)
def test_effective_timeout_scales_the_base(
    base: int | None, multiplier: float, expected: int | None
) -> None:
    """The multiplier scales the base and never lowers a positive bound past 1 s."""
    step = Step(
        number=1, name="one", run=lambda _c, _p: 0, id="one", multiplier=multiplier
    )
    assert effective_timeout(base, step) == expected


def _tools_directory(tmp_path: Path, names: Sequence[str]) -> Path:
    """Return a PATH directory holding one runnable file per name in ``names``.

    WHY the suffix and the body differ by host: ``shutil.which`` matches a bare
    name against ``PATHEXT`` on Windows, so an extensionless file is never found
    however executable it is, and a Windows runner would fail these cases for a
    reason the rule under test has nothing to do with.
    """
    directory = tmp_path / "bin"
    directory.mkdir()
    for name in names:
        if sys.platform == "win32":
            (directory / f"{name}.exe").write_bytes(b"MZ")
            continue
        tool = directory / name
        tool.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        tool.chmod(0o755)
    return directory


def test_preflight_names_the_missing_tool(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A tool a step the run starts declares is caught once, up front, by name."""
    monkeypatch.setenv("PATH", str(_tools_directory(tmp_path, ("git",))))
    steps = (_step(1, "one", tools=("probe-tool",)),)

    with pytest.raises(runner.RunnerError, match="probe-tool is required"):
        runner.preflight(steps, steps, explicit=False)


def test_preflight_ignores_a_tool_only_an_out_of_scope_step_declares(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A step this host cannot run contributes nothing, however it declares.

    The prerequisite is patched rather than read from the host, because the
    point is the rule and not which host runs this test.
    """
    monkeypatch.setenv("PATH", str(_tools_directory(tmp_path, ("git", "present"))))
    monkeypatch.setattr(runner, "prerequisite_unmet", lambda token: token == "probe")
    steps = (
        _step(1, "runs", tools=("present",)),
        _step(2, "skipped", requires=("probe",), tools=("absent",)),
    )

    assert runner.preflight(steps, steps, explicit=False) is None


def test_preflight_honours_the_only_steps_selection(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A step the caller excluded is not in scope, so its tools are not demanded."""
    monkeypatch.setenv("PATH", str(_tools_directory(tmp_path, ("git", "present"))))
    excluded = _step(1, "excluded", tools=("absent",))
    selected = _step(2, "selected", tools=("present",))
    steps = (excluded, selected)

    assert runner.preflight(steps, (selected,), explicit=True) is None
    with pytest.raises(runner.RunnerError, match="absent is required"):
        runner.preflight(steps, steps, explicit=True)


def test_a_skipped_step_is_reported_and_does_not_fail_the_run(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A prerequisite this host cannot satisfy skips its step, naming the token."""
    monkeypatch.setattr(
        runner, "prerequisite_unmet", lambda token: token == "sops-machine-key"
    )
    started: list[int] = []

    def record(number: int, code: int) -> Step[RunContext]:
        """Return a step that records its own dispatch and returns ``code``."""

        def body(_context: RunContext, _paths: tuple[str, ...]) -> int:
            """Record the dispatch, then answer with the step's code."""
            started.append(number)
            return code

        return Step(number=number, name=f"step {number}", run=body, id=f"s{number}")

    steps = (
        record(1, 0),
        Step(
            number=2,
            name="gated",
            run=lambda _context, _paths: 0,
            id="gated",
            requires=("sops-machine-key",),
        ),
    )

    assert runner.dispatch(steps, steps, _options(), tmp_path, _files(tmp_path)) == 0

    assert started == [1]
    assert "not applicable (requires: sops-machine-key)" in capsys.readouterr().out


def test_the_module_probe_runs_live_under_the_prepare_label(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The module probe runs live with the shared ``test[prepare]`` label."""
    calls: list[tuple[tuple[str, ...], dict[str, object]]] = []

    def run(argv: Sequence[str], **options: object) -> Completed:
        """Record the module probe request and answer success."""
        calls.append((tuple(argv), dict(options)))
        return _completed()

    monkeypatch.setattr(stream, "run", run)
    assert runner._modules_available() is True
    assert len(calls) == 1
    argv, options = calls[0]
    assert argv == (runner._PYTHON, "-c", "import yaml")
    assert options["display"] is stream.Display.LIVE
    assert options["label"] == "test[prepare]"
    assert options["check"] is False


def test_prepare_refuses_a_stale_library_exclusion(tmp_path: Path) -> None:
    """The ``lib.nix`` exclusion is self-pruning, so a moved library fails loudly."""
    _write(tmp_path, "tests/src/nucleus_test/one-tests.nix", "1")
    with pytest.raises(runner.RunnerError, match="stale exclusion"):
        runner.prepare(tmp_path, tmp_path)


def test_prepare_lists_the_nix_test_files_in_byte_order(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Every ``tests/**/*.nix`` file is listed, the helper library is not."""
    _write(tmp_path, "tests/lib.nix", "1")
    _write(tmp_path, "tests/src/nucleus_test/b-tests.nix", "1")
    _write(tmp_path, "tests/src/nucleus_test/a-tests.nix", "1")
    _git(monkeypatch)

    files = runner.prepare(tmp_path, tmp_path)

    assert files.nix_files == (
        "tests/src/nucleus_test/a-tests.nix",
        "tests/src/nucleus_test/b-tests.nix",
    )
    assert files.wave.is_dir()
    assert files.nix_config.endswith("min-free = 0")


def test_prepare_drops_the_ignored_test_file(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A test file git ignores is not evaluated."""
    _write(tmp_path, "tests/lib.nix", "1")
    _write(tmp_path, "tests/src/nucleus_test/a-tests.nix", "1")
    _write(tmp_path, "tests/src/nucleus_test/b-tests.nix", "1")
    _git(monkeypatch, ignored=("tests/src/nucleus_test/b-tests.nix",))

    assert runner.prepare(tmp_path, tmp_path).nix_files == (
        "tests/src/nucleus_test/a-tests.nix",
    )


def test_nix_config_keeps_the_callers_settings() -> None:
    """The caller's ``NIX_CONFIG`` survives, followed by the run's own settings."""
    assert nix_config("max-jobs = 4") == (
        "max-jobs = 4\n"
        "experimental-features = dynamic-derivations flakes nix-command\n"
        "min-free = 0"
    )


def test_execute_streams_a_body_without_capture(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A body's streams pass straight through, with no capture buffer."""

    def body(_context: RunContext, _paths: tuple[str, ...]) -> int:
        """Write to both streams, as a step that shells out does."""
        sys.stdout.write("out\n")
        sys.stderr.write("err\n")
        return 0

    step = Step(number=7, name="seven", run=body, id="seven")
    context = RunContext(
        number=7,
        label="test[07 seven]",
        repo_root=tmp_path,
        wave=tmp_path,
        nix_config="",
        quiet=False,
        deadline=None,
        nix_files=(),
    )

    outcome = runner.execute(step, context, timeout=None)

    captured = capsys.readouterr()
    assert outcome.status is Status.PASS
    assert captured.out == "out\n"
    assert captured.err == "err\n"


def test_execute_reports_a_timeout_as_a_failure(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A child that overran the deadline fails the step instead of hanging it."""

    def body(_context: RunContext, _paths: tuple[str, ...]) -> int:
        """Raise what a bounded child raises."""
        raise TimeoutError

    step = Step(number=4, name="four", run=body, id="four")
    context = RunContext(
        number=4,
        label="test[04 four]",
        repo_root=tmp_path,
        wave=tmp_path,
        nix_config="",
        quiet=False,
        deadline=None,
        nix_files=(),
    )

    outcome = runner.execute(step, context, timeout=30)

    assert outcome.status is Status.FAIL
    assert outcome.detail == "step 04 exceeded its 30s timeout"
    assert capsys.readouterr().err == (
        "test[04 four]: error: step 04 exceeded its 30s timeout\n"
    )


def test_run_prints_the_table_and_passes(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Two passing steps report their rows and the closing verdict."""
    steps = (_step(1, "one", name="one"), _step(2, "two", name="two"))

    assert runner.dispatch(steps, steps, _options(), tmp_path, _files(tmp_path)) == 0

    out = capsys.readouterr().out
    assert "test[01 one]: started" in out
    assert "test[02 two]: started" in out
    assert "test[01 one]: finished (0.000 s)" in out
    assert "  step  1  ✓" in out
    assert "  step  2  ✓" in out
    assert "test: all checks passed." in out


def test_run_fails_and_lists_the_failed_step(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A failing step is named in the verdict and exits the run with 1."""
    steps = (_step(1, "one", name="one"), _step(2, "two", 3, name="two"))

    assert runner.dispatch(steps, steps, _options(), tmp_path, _files(tmp_path)) == 1

    captured = capsys.readouterr()
    assert "test: error: some checks failed: steps 02 two" in captured.err
    assert "  Failed steps: 02 two" in captured.out


def test_fail_fast_stops_at_the_first_failure(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """``--fail-fast`` dispatches nothing after the failing step."""
    started: list[int] = []

    def record(number: int, code: int) -> Step[RunContext]:
        """Return a step that records its own dispatch and returns ``code``."""

        def body(_context: RunContext, _paths: tuple[str, ...]) -> int:
            """Record the dispatch, then answer with the step's code."""
            started.append(number)
            return code

        return Step(number=number, name=f"step {number}", run=body, id=f"s{number}")

    steps = (record(1, 1), record(2, 0))

    assert runner.dispatch(steps, steps, _options(), tmp_path, _files(tmp_path)) == 1
    captured = capsys.readouterr()
    assert started == [1]
    assert "test: error: some checks failed: steps 01 step 1" in captured.err


def test_no_fail_fast_runs_every_step(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """``--no-fail-fast`` reaches the summary with every failure listed."""
    steps = (_step(1, "one", 2, name="one"), _step(2, "two", 3, name="two"))

    assert (
        runner.dispatch(
            steps,
            steps,
            _options(fail_fast=False),
            tmp_path,
            _files(tmp_path),
        )
        == 1
    )
    captured = capsys.readouterr()
    assert ("test: error: some checks failed: steps 01 one, 02 two") in captured.err
    assert "  Failed steps: 01 one, 02 two" in captured.out
