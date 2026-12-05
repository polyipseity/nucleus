"""Tests for the ``nucleus check`` entry point's arguments and exit codes."""

from collections.abc import Mapping, Sequence
from pathlib import Path

import pytest

from nucleus import Invocation
from nucleus_check import cli, report
from nucleus_check.checks import registered as registered_steps
from nucleus_check.registration import Registered, StepContext
from nucleus_check.steps import discover
from tests.nucleus_check._steps import write_files, write_step

"""Public API of this test module (empty)."""
__all__ = ()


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
    steps: Sequence[tuple[str, str, str]],
    *,
    mode: str = "any",
) -> None:
    """Point the runner at a fixture tree and a fake preparation step.

    Each item is ``(file name, display name, function body)``; the body decides
    the verdict. ``mode`` is the mode every fixture step declares. Preparation
    writes empty file lists, so no child touches the repository's own check state.
    """
    monkeypatch.setenv("NO_COLOR", "1")
    steps_dir = tmp_path / "check-steps"
    steps_dir.mkdir()
    for filename, name, body in steps:
        write_step(
            steps_dir,
            filename,
            name=name,
            function=f"run_{Path(filename).stem.replace('-', '_')}",
            body=body,
            mode=mode,
        )
    discovered = discover(steps_dir)
    repo_root = tmp_path / "repo"
    (repo_root / "src" / "scripts" / "checks").mkdir(parents=True)
    (repo_root / "src" / "flake.nix").write_text("", encoding="utf-8")
    monkeypatch.setattr(cli, "discover", lambda _checks_dir, _registered: discovered)
    monkeypatch.setattr(cli, "_repository_root", lambda: repo_root)
    monkeypatch.setattr(
        cli,
        "prepare",
        lambda _repo_root, _checks_dir, run_dir: write_files(run_dir),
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
    (checks / "check-steps").mkdir(parents=True)
    (repo_root / "src" / "flake.nix").write_text("", encoding="utf-8")
    monkeypatch.setattr(cli, "_repository_root", lambda: repo_root)
    monkeypatch.setattr(
        cli, "prepare", lambda _repo_root, _checks_dir, run_dir: write_files(run_dir)
    )

    def body(context: StepContext, _paths: tuple[str, ...]) -> int:
        """Report one F2 line and pass."""
        report.print_step_message(context, "python step ran.")
        return 0

    monkeypatch.setattr(
        cli,
        "registered_steps",
        lambda: (Registered(number=1, name="Python", run=body),),
    )

    code = cli.main(_invocation())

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
    _prepare_tree(monkeypatch, tmp_path, (("01-one.sh", "One", "return 0"),))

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
            ("01-one.sh", "One", "return 0"),
            ("02-two.sh", "Two", "printf 'boom\\n'; return 3"),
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
            ("01-one.sh", "One", "return 0"),
            ("02-two.sh", "Two", "return 0"),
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
            ("01-one.sh", "One", "return 0"),
            ("02-two.sh", "Two", "return 0"),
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
            ("01-one.sh", "One", "return 0"),
            ("02-two.sh", "Two", "return 0"),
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
    _prepare_tree(monkeypatch, tmp_path, (("01-one.sh", "One", "return 0"),))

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
    _prepare_tree(monkeypatch, tmp_path, (("01-one.sh", "One", "return 0"),))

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
        (
            (
                "01-one.sh",
                "One",
                '[[ "${STEP_CTX[HAS_ARGS]}" == "true" ]] && [[ "$2" == "AGENTS.md" ]]',
            ),
        ),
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
        (("01-one.sh", "One", '[[ "$2" == "one.sh" ]]'),),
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
    (checks / "check-steps").mkdir(parents=True)
    (repo_root / "src" / "flake.nix").write_text("", encoding="utf-8")
    monkeypatch.setattr(cli, "_repository_root", lambda: repo_root)
    monkeypatch.setattr(
        cli, "prepare", lambda _repo_root, _checks_dir, run_dir: write_files(run_dir)
    )
    seen: list[tuple[bool, tuple[str, ...]]] = []

    def body(context: StepContext, paths: tuple[str, ...]) -> int:
        """Record what the run decided about the scope."""
        seen.append((context.has_args, paths))
        return 0

    monkeypatch.setattr(
        cli,
        "registered_steps",
        lambda: (Registered(number=1, name="Python", run=body),),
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
    _prepare_tree(
        monkeypatch, tmp_path, (("01-one.sh", "One", "return 0"),), mode="full"
    )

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
    _prepare_tree(
        monkeypatch, tmp_path, (("01-one.sh", "One", "return 0"),), mode="full"
    )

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
    _prepare_tree(
        monkeypatch, tmp_path, (("01-one.sh", "One", "return 0"),), mode="scoped"
    )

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
        (("01-one.sh", "One", '[[ "$2" == "AGENTS.md" ]]'),),
        mode="scoped",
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
    """Selection comes before the mode, as it did in ``step-runner.sh``."""
    _prepare_tree(
        monkeypatch, tmp_path, (("01-one.sh", "One", "return 0"),), mode="full"
    )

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
    (checks / "check-steps").mkdir(parents=True)
    (repo_root / "src" / "flake.nix").write_text("", encoding="utf-8")
    monkeypatch.setattr(cli, "_repository_root", lambda: repo_root)
    monkeypatch.setattr(
        cli, "prepare", lambda _repo_root, _checks_dir, run_dir: write_files(run_dir)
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
    assert "services.json not found at src/modules/services.json" in whole_output.err
    assert "apps.schema.json" in whole_output.err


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
    _prepare_tree(monkeypatch, tmp_path, (("01-one.sh", "One", "return 0"),))

    code = cli.main(_invocation(flags=frozenset({"verbose"})))

    captured = capsys.readouterr()
    assert code == 2
    assert "--verbose is not supported by nucleus check" in captured.err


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
            ("01-one.sh", "One", "return 0"),
            ("02-two.sh", "Two", "return 0"),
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
            ("01-one.sh", "One", "return 0"),
            ("02-two.sh", "Two", "return 0"),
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
    _prepare_tree(monkeypatch, tmp_path, (("01-one.sh", "One", "return 0"),))

    code = cli.main(_invocation(flags=frozenset({"list-steps"})))

    captured = capsys.readouterr()
    assert code == 0
    assert captured.out == "01 One\n"
    assert captured.err == ""


def test_the_checks_directory_follows_the_checkout(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Discovery reads the checkout's steps, not the package's frozen snapshot."""
    repo_root = tmp_path / "repo"
    checks = repo_root / "src" / "scripts" / "checks"
    (checks / "check-steps").mkdir(parents=True)
    (repo_root / "src" / "flake.nix").write_text("", encoding="utf-8")
    write_step(checks / "check-steps", "42-live.sh", name="Live", function="run_live")
    monkeypatch.setenv("NUCLEUS_REPO_ROOT", str(repo_root))

    resolved = cli._checks_directory(cli._repository_root())

    assert resolved == checks
    assert tuple(step.number for step in discover(resolved / "check-steps")) == (42,)


def test_help_prints_the_usage_and_exits_zero(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """``--help`` is harmless and prints the surface."""
    code = cli.main(_invocation("--help"))

    captured = capsys.readouterr()
    assert code == 0
    assert captured.out.startswith("usage: nucleus check")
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
    _prepare_tree(monkeypatch, tmp_path, (("01-slow.sh", "Slow", "sleep 5"),))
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
