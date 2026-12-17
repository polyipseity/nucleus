"""Tests for the ``nucleus check`` entry point's arguments and exit codes."""

import sys
import time
from collections.abc import Mapping, Sequence
from pathlib import Path

import pytest

from nucleus import Invocation
from nucleus.core.steps import Mode, Step
from nucleus_check import cli, report
from nucleus_check.checks import registered as registered_steps
from nucleus_check.discovery import DiscoveryError, discover
from nucleus_check.registration import StepContext, StepFn
from tests.nucleus_check._steps import write_files

"""Public API of this test module (empty)."""
__all__ = ()


def _pass(_context: StepContext, _paths: tuple[str, ...]) -> int:
    """Pass without writing anything."""
    return 0


def _boom(_context: StepContext, _paths: tuple[str, ...]) -> int:
    """Write ``boom`` and fail with status 3, as the shell step fixture did."""
    sys.stdout.write("boom\n")
    return 3


def _sleep(_context: StepContext, _paths: tuple[str, ...]) -> int:
    """Sleep well past any deadline the test sets, then pass."""
    time.sleep(5)
    return 0


def _assert_paths(expected: tuple[str, ...]) -> StepFn:
    """Return a body that passes only when the run hands it ``expected``."""

    def body(context: StepContext, paths: tuple[str, ...]) -> int:
        """Pass when the scope is what the test expects."""
        return 0 if context.has_args and paths == expected else 1

    return body


def _step(
    number: int,
    name: str,
    run: StepFn = _pass,
    *,
    mode: Mode = Mode.ANY,
) -> Step[StepContext]:
    """Return a fixture step carrying a Python body, so no shell file is discovered."""
    return Step(number=number, name=name, run=run, mode=mode)


def _invocation(
    *args: str,
    flags: frozenset[str] = frozenset(),
    values: Mapping[str, str] | None = None,
) -> Invocation:
    """Return a ``check`` invocation carrying ``args`` and ``flags``."""
    return Invocation(
        command="check",
        args=args,
        flags=flags,
        values={} if values is None else values,
    )


def _prepare_tree(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    steps: Sequence[Step[StepContext]],
) -> None:
    """Point the runner at a fixture tree and a fake preparation step.

    ``steps`` is the fixture table discovery returns; preparation hands back
    empty file lists, so no child touches the repository's own check state.
    """
    monkeypatch.setenv("NO_COLOR", "1")
    repo_root = tmp_path / "repo"
    repo_root.mkdir()
    monkeypatch.setattr(cli, "discover", lambda _checks_dir, _registered: tuple(steps))
    monkeypatch.setattr(cli, "_repository_root", lambda: repo_root)
    monkeypatch.setattr(
        cli, "prepare", lambda _repo_root, run_dir: write_files(run_dir)
    )


def test_a_registered_python_step_runs_and_reports_its_own_lines(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Discovery merges the table, and the body runs in the runner's process."""
    monkeypatch.setenv("NO_COLOR", "1")
    repo_root = tmp_path / "repo"
    checks = repo_root / "src" / "scripts" / "checks"
    checks.mkdir(parents=True)
    (repo_root / "src" / "flake.nix").write_text("", encoding="utf-8")
    monkeypatch.setattr(cli, "_repository_root", lambda: repo_root)
    monkeypatch.setattr(
        cli, "prepare", lambda _repo_root, run_dir: write_files(run_dir)
    )

    def body(context: StepContext, _paths: tuple[str, ...]) -> int:
        """Report one F2 line and pass."""
        report.print_step_message(context, "python step ran.")
        return 0

    monkeypatch.setattr(
        cli,
        "registered_steps",
        lambda: (Step(number=1, name="Python", run=body),),
    )

    # A passing step's capture is replayed only for a number the caller streams.
    code = cli.main(_invocation("--verbose=01"))

    captured = capsys.readouterr()
    assert code == 0
    assert "=== [01] Python ===" in captured.out
    assert "[step 01] check: python step ran." in captured.out
    assert "  step  1  \u2713" in captured.out
    assert captured.err == ""


def test_a_passing_run_returns_zero(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """One passing fixture step exits 0 and reports its green row."""
    _prepare_tree(monkeypatch, tmp_path, (_step(1, "One"),))

    code = cli.main(_invocation())

    captured = capsys.readouterr()
    assert code == 0
    assert "=== [01] One ===" in captured.out
    assert "  step  1  ✓" in captured.out
    assert captured.out.endswith("check: all checks passed.\n")
    assert captured.err == ""


def test_a_failing_step_returns_one(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A non-zero fixture step exits 1 and names the failed step."""
    _prepare_tree(
        monkeypatch,
        tmp_path,
        (
            _step(1, "One"),
            _step(2, "Two", _boom),
        ),
    )

    code = cli.main(_invocation())

    captured = capsys.readouterr()
    assert code == 1
    assert "  step  2  ✗" in captured.out
    assert "boom\n" in captured.out
    assert "  Failed steps: 2\n" in captured.out
    assert "some checks failed: steps 2" in captured.err


def test_only_steps_runs_the_named_step_and_marks_the_rest_skipped(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """An unselected step keeps a dash row and gets no section header."""
    _prepare_tree(
        monkeypatch,
        tmp_path,
        (
            _step(1, "One"),
            _step(2, "Two"),
        ),
    )

    code = cli.main(_invocation("--only-steps", "02"))

    captured = capsys.readouterr()
    assert code == 0
    assert "=== [02] Two ===" in captured.out
    assert "=== [01] One ===" not in captured.out
    assert "  step  1  –" in captured.out
    assert "  step  2  ✓" in captured.out


def test_only_steps_accepts_the_equals_form(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """``--only-steps=01`` means the same as the space-separated form."""
    _prepare_tree(
        monkeypatch,
        tmp_path,
        (
            _step(1, "One"),
            _step(2, "Two"),
        ),
    )

    code = cli.main(_invocation("--only-steps=01"))

    captured = capsys.readouterr()
    assert code == 0
    assert "=== [01] One ===" in captured.out
    assert "=== [02] Two ===" not in captured.out


def test_the_global_only_steps_value_is_honoured(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Dispatch may consume ``--only-steps`` before the command; it still applies."""
    _prepare_tree(
        monkeypatch,
        tmp_path,
        (
            _step(1, "One"),
            _step(2, "Two"),
        ),
    )

    code = cli.main(_invocation(values={"only-steps": "02"}))

    captured = capsys.readouterr()
    assert code == 0
    assert "=== [02] Two ===" in captured.out
    assert "=== [01] One ===" not in captured.out


def test_an_unknown_step_number_exits_two(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A number no step file declares is a usage error with the known list."""
    _prepare_tree(monkeypatch, tmp_path, (_step(1, "One"),))

    code = cli.main(_invocation("--only-steps", "09"))

    captured = capsys.readouterr()
    assert code == 2
    assert "unknown step number '09'" in captured.err
    assert "known: 01" in captured.err
    assert "usage: nucleus check" in captured.err
    assert captured.out == ""


def test_an_unsupported_argument_exits_two(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The narrow surface rejects an argument it cannot honour."""
    _prepare_tree(monkeypatch, tmp_path, (_step(1, "One"),))

    code = cli.main(_invocation("--frobnicate"))

    captured = capsys.readouterr()
    assert code == 2
    assert "unsupported argument '--frobnicate'" in captured.err
    assert "usage: nucleus check" in captured.err


def test_a_positional_path_reaches_the_step_arguments(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A bare argument is a path the step receives, not an unsupported flag."""
    _prepare_tree(
        monkeypatch,
        tmp_path,
        (_step(1, "One", _assert_paths(("AGENTS.md",))),),
    )

    code = cli.main(_invocation("AGENTS.md"))

    captured = capsys.readouterr()
    assert code == 0
    assert "  step  1  ✓" in captured.out
    assert captured.err == ""


def test_scoped_with_a_path_exits_zero(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The hook's invocation, ``--scoped <path>``, runs and passes a path through."""
    _prepare_tree(
        monkeypatch,
        tmp_path,
        (_step(1, "One", _assert_paths(("one.sh",))),),
    )

    code = cli.main(_invocation("--scoped", "one.sh"))

    captured = capsys.readouterr()
    assert code == 0
    assert "  step  1  ✓" in captured.out
    assert captured.err == ""


def test_scoped_with_no_paths_is_an_empty_scope(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """``--scoped`` alone says the scope is empty, so a step must not scan the tree."""
    monkeypatch.setenv("NO_COLOR", "1")
    repo_root = tmp_path / "repo"
    checks = repo_root / "src" / "scripts" / "checks"
    checks.mkdir(parents=True)
    (repo_root / "src" / "flake.nix").write_text("", encoding="utf-8")
    monkeypatch.setattr(cli, "_repository_root", lambda: repo_root)
    monkeypatch.setattr(
        cli, "prepare", lambda _repo_root, run_dir: write_files(run_dir)
    )
    seen: list[tuple[bool, tuple[str, ...]]] = []

    def body(context: StepContext, paths: tuple[str, ...]) -> int:
        """Record what the run decided about the scope."""
        seen.append((context.has_args, paths))
        return 0

    monkeypatch.setattr(
        cli,
        "registered_steps",
        lambda: (Step(number=1, name="Python", run=body),),
    )

    for invocation in (
        _invocation("--scoped"),
        _invocation(flags=frozenset({"scoped"})),
    ):
        code = cli.main(invocation)
        captured = capsys.readouterr()
        assert code == 0
        assert captured.err == ""

    assert seen == [(True, ()), (True, ())]


def test_a_scoped_run_skips_a_whole_repository_step(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A ``full`` step reads the whole tree, so a scoped run reports the reason."""
    _prepare_tree(monkeypatch, tmp_path, (_step(1, "One", mode=Mode.FULL),))

    code = cli.main(_invocation("--scoped"))

    captured = capsys.readouterr()
    assert code == 0
    assert "=== [01] One === not applicable (mode: full)" in captured.out
    assert "  step  1  –" in captured.out
    assert captured.out.endswith("check: all checks passed.\n")
    assert captured.err == ""


def test_a_whole_tree_run_runs_a_whole_repository_step(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The same step runs when the caller narrowed nothing."""
    _prepare_tree(monkeypatch, tmp_path, (_step(1, "One", mode=Mode.FULL),))

    code = cli.main(_invocation())

    captured = capsys.readouterr()
    assert code == 0
    assert "=== [01] One ===\n" in captured.out
    assert "not applicable" not in captured.out
    assert "  step  1  ✓" in captured.out


def test_a_whole_tree_run_skips_a_step_that_needs_the_callers_paths(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A ``scoped`` step needs a scope, so a whole-tree run does not start it."""
    _prepare_tree(monkeypatch, tmp_path, (_step(1, "One", mode=Mode.SCOPED),))

    code = cli.main(_invocation())

    captured = capsys.readouterr()
    assert code == 0
    assert "=== [01] One === not applicable (mode: scoped)" in captured.out
    assert "  step  1  –" in captured.out


def test_a_scoped_run_runs_a_step_that_needs_the_callers_paths(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A named path is a scope, so the ``scoped`` step runs."""
    _prepare_tree(
        monkeypatch,
        tmp_path,
        (_step(1, "One", _assert_paths(("AGENTS.md",)), mode=Mode.SCOPED),),
    )

    code = cli.main(_invocation("AGENTS.md"))

    captured = capsys.readouterr()
    assert code == 0
    assert "not applicable" not in captured.out
    assert "  step  1  ✓" in captured.out


def test_naming_a_whole_repository_step_runs_it_in_a_scoped_run(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Selection comes before the mode: a named step runs even in a scoped run."""
    _prepare_tree(monkeypatch, tmp_path, (_step(1, "One", mode=Mode.FULL),))

    code = cli.main(_invocation("--scoped", "--only-steps", "01"))

    captured = capsys.readouterr()
    assert code == 0
    assert "=== [01] One ===\n" in captured.out
    assert "not applicable" not in captured.out
    assert "  step  1  ✓" in captured.out


def test_the_registry_steps_run_only_when_the_whole_tree_is_in_scope(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """08 and 15 read the registry as a whole, so only a whole-tree run starts them.

    The fixture checkout holds neither registry, so a run that starts them fails:
    the scoped run's exit 0 is proof that it never did.
    """
    monkeypatch.setenv("NO_COLOR", "1")
    repo_root = tmp_path / "repo"
    checks = repo_root / "src" / "scripts" / "checks"
    checks.mkdir(parents=True)
    (repo_root / "src" / "flake.nix").write_text("", encoding="utf-8")
    monkeypatch.setattr(cli, "_repository_root", lambda: repo_root)
    monkeypatch.setattr(
        cli, "prepare", lambda _repo_root, run_dir: write_files(run_dir)
    )
    registry_steps = tuple(
        step for step in registered_steps() if step.number in (8, 15)
    )
    monkeypatch.setattr(cli, "registered_steps", lambda: registry_steps)

    scoped = cli.main(_invocation("--scoped"))
    scoped_output = capsys.readouterr()
    whole = cli.main(_invocation())
    whole_output = capsys.readouterr()

    assert scoped == 0
    assert scoped_output.out.count("not applicable (mode: full)") == 2
    assert (
        "=== [08] Service registry validation === not applicable (mode: full)"
        in scoped_output.out
    )
    assert scoped_output.err == ""
    assert whole == 1
    # A replayed capture goes to one stream, as the shell's FIFO did, so the
    # step's diagnostics arrive on stdout while the verdict stays on stderr.
    assert (
        f"services.json not found at {Path('src/modules/services.json')}"
        in whole_output.out
    )
    assert "apps.schema.json" in whole_output.out
    assert "some checks failed: steps 8 15" in whole_output.err


def test_a_missing_checks_directory_is_one_error_line(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """An unwalkable checks directory exits 1 with one line, never a traceback."""
    monkeypatch.setenv("NO_COLOR", "1")
    repo_root = tmp_path / "repo"
    (repo_root / "src").mkdir(parents=True)
    (repo_root / "src" / "flake.nix").write_text("", encoding="utf-8")
    monkeypatch.setattr(cli, "_repository_root", lambda: repo_root)
    monkeypatch.setattr(cli, "_checks_directory", lambda _repo_root: tmp_path / "gone")

    code = cli.main(_invocation())

    captured = capsys.readouterr()
    assert code == 1
    assert captured.out == ""
    assert "gone" in captured.err
    assert "cannot be read" in captured.err
    assert captured.err.count("\n") == 1


def test_an_unsupported_global_flag_exits_two(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A flag dispatch accepted but the runner cannot honour is reported, not ignored."""
    _prepare_tree(monkeypatch, tmp_path, (_step(1, "One"),))

    code = cli.main(_invocation(flags=frozenset({"quiet"})))

    captured = capsys.readouterr()
    assert code == 2
    assert "--quiet is not supported by nucleus check" in captured.err


def test_scoped_is_accepted_in_both_invocation_forms(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """``--scoped`` runs every step, whether it arrived as an argument or a flag."""
    _prepare_tree(
        monkeypatch,
        tmp_path,
        (
            _step(1, "One"),
            _step(2, "Two"),
        ),
    )

    for invocation in (
        _invocation("--scoped"),
        _invocation(flags=frozenset({"scoped"})),
    ):
        code = cli.main(invocation)
        captured = capsys.readouterr()
        assert code == 0
        assert "=== [01] One ===" in captured.out
        assert "=== [02] Two ===" in captured.out
        assert captured.err == ""


def test_list_steps_prints_numbers_and_names_and_runs_nothing(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """``--list-steps`` names each step once and exits without a header or table."""
    _prepare_tree(
        monkeypatch,
        tmp_path,
        (
            _step(1, "One"),
            _step(2, "Two"),
        ),
    )

    code = cli.main(_invocation("--list-steps"))

    captured = capsys.readouterr()
    assert code == 0
    assert captured.out == "01 One\n02 Two\n"
    assert captured.err == ""


def test_the_list_steps_flag_from_dispatch_is_honoured(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Dispatch may consume ``--list-steps`` before the command; it still applies."""
    _prepare_tree(monkeypatch, tmp_path, (_step(1, "One"),))

    code = cli.main(_invocation(flags=frozenset({"list-steps"})))

    captured = capsys.readouterr()
    assert code == 0
    assert captured.out == "01 One\n"
    assert captured.err == ""


def test_the_checks_directory_follows_the_checkout(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The leftover-step guard reads the checkout's package, not a frozen snapshot."""
    repo_root = tmp_path / "repo"
    checks = repo_root / "src" / "nucleus_check" / "checks"
    checks.mkdir(parents=True)
    (repo_root / "src" / "flake.nix").write_text("", encoding="utf-8")
    (checks / "42-live.sh").write_text("echo live\n", encoding="utf-8")
    monkeypatch.setenv("NUCLEUS_REPO_ROOT", str(repo_root))

    resolved = cli._checks_directory(cli._repository_root())

    assert resolved == checks
    with pytest.raises(DiscoveryError, match="42-live.sh"):
        discover(resolved)


def test_help_prints_the_usage_and_exits_zero(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """``--help`` is harmless and prints the surface."""
    code = cli.main(_invocation("--help"))

    captured = capsys.readouterr()
    assert code == 0
    assert captured.out.startswith("usage: nucleus check")
    assert "--list-steps" in captured.out
    assert captured.err == ""


def test_a_malformed_timeout_exits_two(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """``NUCLEUS_STEP_TIMEOUT`` must be whole seconds, as the shell requires."""
    monkeypatch.setenv("NUCLEUS_STEP_TIMEOUT", "soon")

    code = cli.main(_invocation())

    captured = capsys.readouterr()
    assert code == 2
    assert "NUCLEUS_STEP_TIMEOUT must be whole seconds" in captured.err
    assert "usage: nucleus check" in captured.err


def test_a_fired_timeout_fails_the_run(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The environment deadline reaches the child and a breach fails the run."""
    _prepare_tree(monkeypatch, tmp_path, (_step(1, "Slow", _sleep),))
    monkeypatch.setenv("NUCLEUS_STEP_TIMEOUT", "1")

    code = cli.main(_invocation())

    captured = capsys.readouterr()
    assert code == 1
    assert "step 01 exceeded its 1s timeout" in captured.out
    assert "  step  1  ✗" in captured.out


def test_the_recorded_repository_root_reaches_the_live_checkout(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """An installed command finds the checkout the system file records."""
    repo_root = tmp_path / "repo"
    (repo_root / "src").mkdir(parents=True)
    (repo_root / "src" / "flake.nix").write_text("", encoding="utf-8")
    recorded = tmp_path / "repo-root"
    recorded.write_text(f"{repo_root}\n", encoding="utf-8")
    monkeypatch.delenv("NUCLEUS_REPO_ROOT", raising=False)
    monkeypatch.setenv("NUCLEUS_REPO_ROOT_SYSTEM_FILE", str(recorded))

    assert cli._repository_root() == repo_root


def test_a_root_that_is_not_a_checkout_is_reported(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A caller-supplied root is validated, never trusted."""
    monkeypatch.setenv("NUCLEUS_REPO_ROOT", str(tmp_path))

    with pytest.raises(cli.RunnerError, match="is not a nucleus checkout"):
        cli._repository_root()


def test_help_wins_over_a_malformed_timeout(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Usage must answer without reading a deadline the run would have refused."""
    monkeypatch.setenv("NUCLEUS_STEP_TIMEOUT", "soon")

    assert cli.main(_invocation("--help")) == 0
    assert capsys.readouterr().out.startswith("usage: nucleus check")


def test_list_steps_wins_over_a_malformed_timeout(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The step table is static, so listing it cannot depend on the deadline."""
    monkeypatch.setenv("NUCLEUS_STEP_TIMEOUT", "soon")
    _prepare_tree(monkeypatch, tmp_path, ())

    assert cli.main(_invocation("--list-steps")) == 0


def _emit(message: str) -> StepFn:
    """Return a passing body that reports ``message`` through the step's own lines."""

    def body(context: StepContext, _paths: tuple[str, ...]) -> int:
        """Report one message and pass."""
        report.print_step_message(context, message)
        return 0

    return body


def _record(seen: list[int]) -> StepFn:
    """Return a passing body that appends its step number to ``seen``."""

    def body(_context: StepContext, _paths: tuple[str, ...]) -> int:
        """Record the execution and pass."""
        seen.append(1)
        return 0

    return body


def test_fail_fast_stops_at_the_first_failure(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """``--fail-fast`` exits at the failing step, so the step after it never runs."""
    seen: list[int] = []
    _prepare_tree(
        monkeypatch,
        tmp_path,
        (
            _step(1, "One"),
            _step(2, "Two", _boom),
            _step(3, "Three", _record(seen)),
        ),
    )

    code = cli.main(_invocation("--fail-fast"))

    captured = capsys.readouterr()
    assert code == 1
    assert seen == []
    assert captured.err != ""


def test_no_fail_fast_keeps_running_after_a_failure(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """``--no-fail-fast`` runs every selected step, which is the check default."""
    seen: list[int] = []
    _prepare_tree(
        monkeypatch,
        tmp_path,
        (
            _step(1, "One"),
            _step(2, "Two", _boom),
            _step(3, "Three", _record(seen)),
        ),
    )

    code = cli.main(_invocation("--no-fail-fast"))

    captured = capsys.readouterr()
    assert code == 1
    assert seen == [1]
    assert "  step  3  ✓" in captured.out


def test_verbose_streams_a_step_that_would_otherwise_stay_quiet(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A passing step's capture is replayed only when the caller names its number."""
    _prepare_tree(
        monkeypatch,
        tmp_path,
        (
            _step(1, "One", _emit("quiet by default.")),
            _step(2, "Two"),
        ),
    )

    first = cli.main(_invocation())
    plain = capsys.readouterr()
    second = cli.main(_invocation("--verbose=01"))
    streamed = capsys.readouterr()

    assert first == 0
    assert second == 0
    assert "quiet by default." not in plain.out
    assert "[step 01] check: quiet by default." in streamed.out
    assert "  step  2  ✓" in streamed.out


def test_a_bare_verbose_streams_every_step(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """``--verbose`` without a value is the wildcard the shell runner used."""
    _prepare_tree(
        monkeypatch,
        tmp_path,
        (
            _step(1, "One", _emit("first line.")),
            _step(2, "Two", _emit("second line.")),
        ),
    )

    code = cli.main(_invocation("--verbose"))

    captured = capsys.readouterr()
    assert code == 0
    assert "[step 01] check: first line." in captured.out
    assert "[step 02] check: second line." in captured.out


def test_no_verbose_after_verbose_silences_again(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The tokens after the command apply in the order the caller wrote them."""
    _prepare_tree(
        monkeypatch,
        tmp_path,
        (_step(1, "One", _emit("should stay hidden.")),),
    )

    code = cli.main(_invocation("--verbose=01", "--no-verbose"))

    captured = capsys.readouterr()
    assert code == 0
    assert "should stay hidden." not in captured.out


def test_verbose_changes_nothing_about_the_selection(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Streaming narrows the replay, never which steps run."""
    _prepare_tree(
        monkeypatch,
        tmp_path,
        (
            _step(1, "One", _emit("unselected.")),
            _step(2, "Two", _emit("selected.")),
        ),
    )

    code = cli.main(_invocation("--only-steps", "02", "--verbose"))

    captured = capsys.readouterr()
    assert code == 0
    assert "=== [02] Two ===" in captured.out
    assert "=== [01] One ===" not in captured.out
    assert "  step  1  –" in captured.out
    assert "unselected." not in captured.out
    assert "[step 02] check: selected." in captured.out


def test_full_with_paths_forces_a_whole_tree_run(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """``--full`` outranks a named path, so a scoped-only step stays unselected."""
    _prepare_tree(
        monkeypatch,
        tmp_path,
        (_step(1, "One", mode=Mode.SCOPED),),
    )

    code = cli.main(_invocation("--full", "AGENTS.md"))

    captured = capsys.readouterr()
    assert code == 0
    assert "=== [01] One === not applicable (mode: scoped)" in captured.out


def test_both_scope_flags_exit_two(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The pair states opposite decisions, so accepting both would be a guess."""
    _prepare_tree(monkeypatch, tmp_path, (_step(1, "One"),))

    code = cli.main(_invocation("--scoped", "--full"))

    captured = capsys.readouterr()
    assert code == 2
    assert "cannot specify both --scoped and --full" in captured.err


def test_online_reaches_the_step_context(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A step that can reach the network sees the caller's request."""
    seen: list[bool] = []

    def body(context: StepContext, _paths: tuple[str, ...]) -> int:
        """Record what the run said about the network."""
        seen.append(context.online)
        return 0

    _prepare_tree(monkeypatch, tmp_path, (_step(1, "One", body),))

    assert cli.main(_invocation("--online")) == 0
    capsys.readouterr()
    assert cli.main(_invocation()) == 0
    capsys.readouterr()

    assert seen == [True, False]


def test_packer_help_prints_its_own_usage(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Each subcommand documents its own flags and paths."""
    code = cli.main(_invocation("packer", "--help"))

    captured = capsys.readouterr()
    assert code == 0
    assert captured.out.startswith("usage: nucleus check packer")
    assert "--validate-only" in captured.out
    assert captured.err == ""


def test_shell_help_prints_its_own_usage(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """``sh`` documents the scope flag it accepts and no other."""
    code = cli.main(_invocation("sh", "-h"))

    captured = capsys.readouterr()
    assert code == 0
    assert captured.out.startswith("usage: nucleus check sh")
    assert "--scoped" in captured.out


def test_pwsh_help_prints_its_own_usage(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """``pwsh`` documents the paths it narrows to."""
    code = cli.main(_invocation("pwsh", "--help"))

    captured = capsys.readouterr()
    assert code == 0
    assert captured.out.startswith("usage: nucleus check pwsh")


def test_packer_hands_its_paths_and_validate_only_to_the_step(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The subcommand word selects the standalone verb, with its own flags."""
    seen: list[tuple[tuple[str, ...], bool]] = []

    def fake_packer(
        _repo_root: Path,
        _run_dir: Path,
        paths: tuple[str, ...],
        *,
        validate_only: bool,
        timeout: float | None,
    ) -> int:
        """Record the request and pass."""
        seen.append((paths, validate_only))
        return 0

    _prepare_tree(monkeypatch, tmp_path, ())
    monkeypatch.setattr(cli.subcommands, "packer", fake_packer)

    code = cli.main(_invocation("packer", "--validate-only", "src/vms/"))

    captured = capsys.readouterr()
    assert code == 0
    assert seen == [(("src/vms/",), True)]
    assert captured.out == ""


def test_shell_hands_its_scope_to_the_step(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """``--scoped`` with no paths is an empty scope, not the whole tree."""
    seen: list[tuple[tuple[str, ...], bool]] = []

    def fake_shell(
        _repo_root: Path,
        _run_dir: Path,
        paths: tuple[str, ...],
        *,
        scoped: bool,
        timeout: float | None,
    ) -> int:
        """Record the request and pass."""
        seen.append((paths, scoped))
        return 0

    _prepare_tree(monkeypatch, tmp_path, ())
    monkeypatch.setattr(cli.subcommands, "shell", fake_shell)

    code = cli.main(_invocation("sh", "--scoped"))

    captured = capsys.readouterr()
    assert code == 0
    assert seen == [((), True)]
    assert captured.out == ""


def test_pwsh_runs_only_the_powershell_step(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The subcommand maps onto step 02, so step 01 keeps a dash row."""
    seen: list[int] = []
    _prepare_tree(
        monkeypatch,
        tmp_path,
        (
            _step(1, "One", _record(seen)),
            _step(2, "Two", _record(seen)),
        ),
    )

    code = cli.main(_invocation("pwsh"))

    captured = capsys.readouterr()
    assert code == 0
    assert seen == [1]
    assert "=== [02] Two ===" in captured.out
    assert "  step  1  –" in captured.out


def test_a_flag_the_subcommand_does_not_accept_exits_two(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """``packer`` takes ``--validate-only`` only, so a scope flag is a mistake."""
    _prepare_tree(monkeypatch, tmp_path, ())

    code = cli.main(_invocation("packer", "--scoped"))

    captured = capsys.readouterr()
    assert code == 2
    assert "unsupported argument '--scoped' for 'packer'" in captured.err
    assert "usage: nucleus check" in captured.err
