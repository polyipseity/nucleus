"""Tests for the prepared file lists and for running one check step."""

import time
from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path

import pytest

from nucleus.core import process
from nucleus.core.process import Completed
from nucleus_check import report
from nucleus_check.execute import RunnerError, execute, prepare
from nucleus_check.registration import StepContext
from nucleus_check.steps import Status, Step
from tests.nucleus_check._steps import completed, write_files

"""Public API of this test module (empty)."""
__all__ = ()


def _write(root: Path, name: str, text: str = "") -> None:
    """Write one text file under ``root``, creating its parent."""
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _git(
    monkeypatch: pytest.MonkeyPatch,
    ignored: tuple[str, ...] = (),
    tracked: tuple[str, ...] = (),
) -> None:
    """Answer the git queries the prepared lists make, ignoring ``ignored``.

    ``rev-parse`` reports a work tree, ``check-ignore`` names every queried path
    in ``ignored`` and exits 1 otherwise, which is what git does when nothing in
    a batch is ignored, and ``ls-files`` names ``tracked`` so a test can tell an
    index reader from a worktree walk.
    """

    def fake_run(
        argv: tuple[str, ...],
        **_options: Mapping[str, str] | Path | float | bool | None,
    ) -> Completed:
        """Answer one git query by the subcommand it asks for."""
        if "rev-parse" in argv:
            return completed(stdout="true\n")
        if "ls-files" in argv:
            return completed(stdout="".join(f"{path}\n" for path in tracked))
        if "check-ignore" in argv:
            queried = argv[argv.index("--") + 1 :]
            flagged = tuple(path for path in queried if path in ignored)
            return completed(
                returncode=0 if flagged else 1,
                stdout="".join(f"{path}\n" for path in flagged),
            )
        raise AssertionError(f"unexpected child: {argv}")

    monkeypatch.setattr(process, "run", fake_run)


def _fixture(root: Path) -> None:
    """Create one file of each prepared list, plus the entries each list drops."""
    _write(root, "src/modules/one.nix")
    _write(root, "vendor/two.nix")
    _write(root, "src/data/one.json")
    _write(root, "src/data/one.schema.json")
    _write(root, "vendor/three.json")
    _write(root, "src/data/notes.yml")
    _write(root, ".github/workflows/ci.yml")
    _write(root, "src/scripts/one.sh")
    _write(root, "vendor/run.sh")


def test_prepare_builds_the_four_lists_the_shell_lists_held(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Each list keeps its name match, its vendor rule, and its sort."""
    _fixture(tmp_path)
    _git(monkeypatch)

    files = prepare(tmp_path, tmp_path)

    assert files.cached_nix_paths == ("./src/modules/one.nix",)
    assert files.cached_yaml_paths == (
        "./.github/workflows/ci.yml",
        "./src/data/notes.yml",
    )
    assert files.cached_json_paths == ("src/data/one.json",)
    assert files.cached_shell_paths == ("./src/scripts/one.sh",)
    assert files.wave.is_dir()


def test_prepare_drops_the_paths_git_ignores(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The gitignore filter removes a matching path, as the shell filter did."""
    _fixture(tmp_path)
    _git(monkeypatch, ignored=("./src/modules/one.nix", "src/data/one.json"))

    files = prepare(tmp_path, tmp_path)

    assert files.cached_nix_paths == ()
    assert files.cached_json_paths == ()


def test_prepare_lists_a_symlink_find_would_have_printed(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """``find -name`` printed a symlink, so the YAML list still names it."""
    _write(tmp_path, "src/configs/real.yml")
    (tmp_path / "src/configs/link.yml").symlink_to(tmp_path / "src/configs/real.yml")
    _git(monkeypatch)

    files = prepare(tmp_path, tmp_path)

    assert files.cached_yaml_paths == (
        "./src/configs/link.yml",
        "./src/configs/real.yml",
    )


def test_prepare_keeps_the_callers_nix_config(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """``merge_nix_config`` appends the features and ``min-free`` to what it inherits."""
    _git(monkeypatch)
    monkeypatch.setenv("NIX_CONFIG", "max-jobs = 4")

    files = prepare(tmp_path, tmp_path)

    assert files.nix_config == (
        "max-jobs = 4\nexperimental-features = nix-command flakes\nmin-free = 0"
    )


def test_prepare_lists_the_paths_git_would_not_ignore_and_drops_the_rest(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The walk decides what is listed; the index never does.

    ``filter_gitignored`` subtracted what ``git check-ignore`` named and passed
    the whole input through when it named nothing, so a path absent from the
    index still passed while a path in the index but absent from disk was never
    printed. The fixture keeps an index-only path and a disk-only path apart so
    an index reader would fail both assertions.
    """
    _write(tmp_path, "src/tracked.nix")
    _write(tmp_path, "src/disk_only.nix")
    _write(tmp_path, "src/ignored.nix")
    _write(tmp_path, "src/scripts/kept.sh")
    _git(
        monkeypatch,
        ignored=("./src/ignored.nix",),
        tracked=("src/index_only.nix", "src/tracked.nix"),
    )

    files = prepare(tmp_path, tmp_path)

    assert files.cached_nix_paths == ("./src/disk_only.nix", "./src/tracked.nix")
    assert files.cached_shell_paths == ("./src/scripts/kept.sh",)


def test_prepare_prunes_only_the_top_level_vendor_directory(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A nested ``vendor`` survives, because ``find -path ./vendor`` only pruned one.

    The ``.nix`` and ``.sh`` lists stop at the checkout's own ``vendor`` and walk
    every other one, so a vendored directory under a platform directory still
    reaches steps 03 and 12.
    """
    _write(tmp_path, "vendor/root.nix")
    _write(tmp_path, "vendor/deep/root.sh")
    _write(tmp_path, "src/platforms/macOS/vendor/tool.nix")
    _write(tmp_path, "src/platforms/macOS/vendor/tool.sh")
    _git(monkeypatch)

    files = prepare(tmp_path, tmp_path)

    assert files.cached_nix_paths == ("./src/platforms/macOS/vendor/tool.nix",)
    assert files.cached_shell_paths == ("./src/platforms/macOS/vendor/tool.sh",)


def test_prepare_reports_a_git_failure_as_a_runner_error(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A git child that fails is a hard error, never an empty list."""
    _write(tmp_path, "src/one.nix")

    def failing(
        argv: tuple[str, ...],
        **_options: Mapping[str, str] | Path | float | bool | None,
    ) -> Completed:
        """Report a work tree, then fail the ignore query as a broken repo would."""
        if "rev-parse" in argv:
            return completed(stdout="true\n")
        return completed(returncode=128, stderr="fatal: index file corrupt\n")

    monkeypatch.setattr(process, "run", failing)

    with pytest.raises(RunnerError, match="cannot prepare the check file lists"):
        prepare(tmp_path, tmp_path)


def test_a_step_without_a_python_body_is_an_error_naming_it(tmp_path: Path) -> None:
    """No shell step is left to source, so a declared file cannot run."""
    step = Step(number=5, name="Legacy", path=tmp_path / "05-legacy.sh")

    with pytest.raises(RunnerError, match=r"step 05 \(Legacy\) has no Python body"):
        execute(step, repo_root=tmp_path, files=write_files(tmp_path), timeout=10)


def test_a_python_step_gets_the_paths_and_the_prepared_lists(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A body reads the caller's paths and the run's prepared discoveries."""
    seen: dict[str, object] = {}

    def body(context: StepContext, paths: tuple[str, ...]) -> int:
        """Record the context it was handed, report one line, and pass."""
        seen["paths"] = paths
        seen["has_args"] = context.has_args
        seen["shell"] = context.shell_paths
        seen["nix"] = context.cached_nix_paths
        report.print_step_message(context, "python step ran.")
        return 0

    step = Step(number=7, name="Python", run=body)
    files = replace(write_files(tmp_path), cached_nix_paths=("a.nix", "b.nix"))

    outcome = execute(
        step,
        repo_root=tmp_path,
        files=files,
        timeout=10,
        arguments=("AGENTS.md", "a.sh", "b.nix"),
    )

    captured = capsys.readouterr()
    assert outcome.status is Status.PASS
    assert seen["paths"] == ("AGENTS.md", "a.sh", "b.nix")
    assert seen["has_args"] is True
    assert seen["shell"] == ("a.sh",)
    assert seen["nix"] == ("a.nix", "b.nix")
    assert captured.out == "[step 07] check: python step ran.\n"


def test_a_python_step_that_fails_replays_nothing(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The body already wrote to the console, so the failure adds no replay."""

    def body(context: StepContext, _paths: tuple[str, ...]) -> int:
        """Report one line and fail with status 3."""
        report.print_step_message(context, "about to fail.")
        return 3

    step = Step(number=8, name="Failing", run=body)

    outcome = execute(step, repo_root=tmp_path, files=write_files(tmp_path), timeout=10)

    captured = capsys.readouterr()
    assert outcome.status is Status.FAIL
    assert outcome.detail == "exited with status 3"
    assert captured.out == "[step 08] check: about to fail.\n"
    assert captured.err == ""


def test_a_python_step_that_overruns_its_deadline_fails_with_the_shell_message(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """An in-process body cannot be killed, so the deadline is checked on return."""

    def body(_context: StepContext, _paths: tuple[str, ...]) -> int:
        """Sleep past the deadline and still report success."""
        time.sleep(0.3)
        return 0

    step = Step(number=9, name="Slow", run=body)

    outcome = execute(
        step, repo_root=tmp_path, files=write_files(tmp_path), timeout=0.1
    )

    captured = capsys.readouterr()
    assert outcome.status is Status.FAIL
    assert outcome.detail == "step 09 exceeded its 0.1s timeout"
    assert captured.out == "step 09 exceeded its 0.1s timeout\n"


def test_a_python_step_hands_its_context_a_deadline(tmp_path: Path) -> None:
    """The deadline lets a body bound the children it starts."""
    remaining: list[float | None] = []

    def body(context: StepContext, _paths: tuple[str, ...]) -> int:
        """Record the time the context says is left."""
        remaining.append(context.remaining())
        return 0

    step = Step(number=6, name="Deadline", run=body)

    execute(step, repo_root=tmp_path, files=write_files(tmp_path), timeout=10)

    assert len(remaining) == 1
    assert remaining[0] is not None
    assert 0 < remaining[0] <= 10
