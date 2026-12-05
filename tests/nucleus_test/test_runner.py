"""Tests for the prepared run, the deadline, and one run's dispatch and report."""

import sys
from collections.abc import Mapping
from pathlib import Path

import pytest

from nucleus.core import process
from nucleus.core.output import Palette
from nucleus.core.process import Completed
from nucleus_test import runner
from nucleus_test.registration import Mode, Registered, RunContext

"""Public API of this test module (empty)."""
__all__ = ()

"""A palette with both streams plain, so assertions read the text not the escapes."""
_PLAIN = Palette(stdout_enabled=False, stderr_enabled=False)


def _write(root: Path, name: str, text: str = "") -> None:
    """Write one text file under ``root``, creating its parent."""
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _completed(returncode: int = 0, stdout: str = "", stderr: str = "") -> Completed:
    """Return a finished child the way ``process.run`` reports one."""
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

    monkeypatch.setattr(process, "run", fake_run)


def _step(
    number: int, step_id: str, code: int = 0, *, name: str = "Step"
) -> Registered:
    """Return a fixture step whose body returns ``code`` without side effects."""
    return Registered(
        number=number,
        step_id=step_id,
        name=name,
        run=lambda _context, _paths: code,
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
        verbose_ids=(),
        timeout=60,
        has_args=False,
    )


@pytest.mark.parametrize(
    ("base", "multiplier", "expected"),
    [(None, 3.0, None), (60, 1.0, 60), (60, 2.0, 120), (1, 0.1, 1), (0, 3.0, 0)],
)
def test_effective_timeout_scales_the_base(
    base: int | None, multiplier: float, expected: int | None
) -> None:
    """The multiplier scales the base and never lowers a positive bound past 1 s."""
    step = Registered(
        number=1, step_id="one", name="One", run=lambda _c, _p: 0, multiplier=multiplier
    )
    assert runner.effective_timeout(base, step) == expected


def test_preflight_names_the_missing_tool(monkeypatch: pytest.MonkeyPatch) -> None:
    """A tool the suites need is caught once, up front, by name."""
    monkeypatch.setenv("PATH", "")
    with pytest.raises(runner.RunnerError, match="bash is required"):
        runner.preflight()


def test_prepare_refuses_a_stale_library_exclusion(tmp_path: Path) -> None:
    """The ``lib.nix`` exclusion is self-pruning, so a moved library fails loudly."""
    _write(tmp_path, "tests/modules/one-tests.nix", "1")
    with pytest.raises(runner.RunnerError, match="stale exclusion"):
        runner.prepare(tmp_path, tmp_path)


def test_prepare_lists_the_nix_test_files_in_byte_order(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Every ``tests/**/*.nix`` file is listed, the helper library is not."""
    _write(tmp_path, "tests/lib.nix", "1")
    _write(tmp_path, "tests/modules/b-tests.nix", "1")
    _write(tmp_path, "tests/modules/a-tests.nix", "1")
    _git(monkeypatch)

    files = runner.prepare(tmp_path, tmp_path)

    assert files.nix_files == (
        "tests/modules/a-tests.nix",
        "tests/modules/b-tests.nix",
    )
    assert files.wave.is_dir()
    assert files.nix_config.endswith("min-free = 0")


def test_prepare_drops_the_ignored_test_file(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A test file git ignores is not evaluated."""
    _write(tmp_path, "tests/lib.nix", "1")
    _write(tmp_path, "tests/modules/a-tests.nix", "1")
    _write(tmp_path, "tests/modules/b-tests.nix", "1")
    _git(monkeypatch, ignored=("tests/modules/b-tests.nix",))

    assert runner.prepare(tmp_path, tmp_path).nix_files == (
        "tests/modules/a-tests.nix",
    )


def test_nix_config_keeps_the_callers_settings() -> None:
    """The caller's ``NIX_CONFIG`` survives, followed by the run's own settings."""
    assert runner._nix_config("max-jobs = 4") == (
        "max-jobs = 4\nexperimental-features = nix-command flakes\nmin-free = 0"
    )


def test_execute_captures_both_streams(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A body's stdout and stderr land in one capture under the step's header."""

    def body(_context: RunContext, _paths: tuple[str, ...]) -> int:
        """Write to both streams, as a step that shells out does."""
        sys.stdout.write("out\n")
        sys.stderr.write("err\n")
        return 0

    step = Registered(number=7, step_id="seven", name="Seven", run=body)
    context = RunContext(
        number=7,
        step_id="seven",
        repo_root=tmp_path,
        wave=tmp_path,
        nix_config="",
        has_args=False,
        quiet=False,
        deadline=None,
        nix_files=(),
    )

    outcome, capture = runner.execute(step, context, timeout=None)

    assert outcome.status.name == "PASS"
    assert capture.header == "=== [07] Seven ==="
    assert capture.lines == ("out", "err")
    assert capsys.readouterr().out == ""


def test_execute_reports_a_timeout_as_a_failure(tmp_path: Path) -> None:
    """A child that overran the deadline fails the step instead of hanging it."""

    def body(_context: RunContext, _paths: tuple[str, ...]) -> int:
        """Raise what a bounded child raises."""
        raise TimeoutError

    step = Registered(number=4, step_id="four", name="Four", run=body)
    context = RunContext(
        number=4,
        step_id="four",
        repo_root=tmp_path,
        wave=tmp_path,
        nix_config="",
        has_args=False,
        quiet=False,
        deadline=None,
        nix_files=(),
    )

    outcome, capture = runner.execute(step, context, timeout=30)

    assert outcome.status.name == "FAIL"
    assert outcome.detail == "step 04 exceeded its 30s timeout"
    assert capture.lines == ("test: step 04 exceeded its 30s timeout",)


def test_run_prints_the_table_and_passes(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Two passing steps report their rows and the closing verdict."""
    steps = (_step(1, "one", name="One"), _step(2, "two", name="Two"))

    assert runner.run(steps, steps, tmp_path, _files(tmp_path), _options(), _PLAIN) == 0

    out = capsys.readouterr().out
    assert "test: [1/2] step 01 One started" in out
    assert "test: [2/2] step 02 Two started" in out
    assert "test: step 01 finished" in out
    assert "  step  1  ✓" in out
    assert "  step  2  ✓" in out
    assert "test: all checks passed." in out


def test_run_fails_and_lists_the_failed_step(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A failing step is named in the verdict and exits the run with 1."""
    steps = (_step(1, "one", name="One"), _step(2, "two", 3, name="Two"))

    assert runner.run(steps, steps, tmp_path, _files(tmp_path), _options(), _PLAIN) == 1

    captured = capsys.readouterr()
    assert "test: error: some checks failed: steps 2" in captured.err
    assert "  Failed steps: 2" in captured.out


def test_fail_fast_stops_at_the_first_failure(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """``--fail-fast`` dispatches nothing after the failing step."""
    started: list[int] = []

    def record(number: int, code: int) -> Registered:
        """Return a step that records its own dispatch and returns ``code``."""

        def body(_context: RunContext, _paths: tuple[str, ...]) -> int:
            """Record the dispatch, then answer with the step's code."""
            started.append(number)
            return code

        return Registered(
            number=number, step_id=f"s{number}", name=f"S{number}", run=body
        )

    steps = (record(1, 1), record(2, 0))

    assert runner.run(steps, steps, tmp_path, _files(tmp_path), _options(), _PLAIN) == 1
    captured = capsys.readouterr()
    assert started == [1]
    assert "test: error: some checks failed: steps 1" in captured.err


def test_no_fail_fast_runs_every_step(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """``--no-fail-fast`` reaches the summary with every failure listed."""
    steps = (_step(1, "one", 2, name="One"), _step(2, "two", 3, name="Two"))

    assert (
        runner.run(
            steps,
            steps,
            tmp_path,
            _files(tmp_path),
            _options(fail_fast=False),
            _PLAIN,
        )
        == 1
    )
    captured = capsys.readouterr()
    assert "test: error: some checks failed: steps 1 2" in captured.err
    assert "  Failed steps: 1 2" in captured.out


def test_a_step_whose_mode_does_not_fit_is_skipped(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A full-tree step reports why it did not start and the run still passes."""
    steps = (
        Registered(
            number=1, step_id="one", name="One", run=lambda _c, _p: 1, mode=Mode.FULL
        ),
    )

    assert (
        runner.run(
            steps,
            steps,
            tmp_path,
            _files(tmp_path),
            runner.Options(
                only=None,
                quiet=False,
                fail_fast=True,
                verbose_ids=(),
                timeout=60,
                has_args=True,
            ),
            _PLAIN,
        )
        == 0
    )
    out = capsys.readouterr().out
    assert "=== [01] One === not applicable (mode: full)" in out
    assert "  step  1  –" in out


def test_an_explicitly_selected_step_runs_whatever_its_mode(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """``--only-steps`` wins over the mode, as the shell runner's order did."""
    steps = (
        Registered(
            number=1, step_id="one", name="One", run=lambda _c, _p: 0, mode=Mode.FULL
        ),
    )

    assert (
        runner.run(
            steps,
            steps,
            tmp_path,
            _files(tmp_path),
            _options(only=("one",)),
            _PLAIN,
        )
        == 0
    )
    out = capsys.readouterr().out
    assert "not applicable" not in out
    assert "test: all checks passed." in out
