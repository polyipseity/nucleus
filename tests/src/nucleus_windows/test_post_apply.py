"""Tests for the post-apply sequence."""

import pathlib

import pytest

from nucleus_windows import post_apply

"""Public API of this module."""
__all__: tuple[str, ...] = ()


class _Runner:
    """A step runner that records what ran and how each step answered."""

    def __init__(self, failing: tuple[str, ...] = ()) -> None:
        """Record the steps that should fail."""
        self.calls: list[str] = []
        self._failing = set(failing)

    def __call__(self, name: str, _repo_root: pathlib.Path) -> bool:
        """Record the step and answer whether it succeeded."""
        self.calls.append(name)
        return name not in self._failing


def _run(
    tmp_path: pathlib.Path,
    *,
    options: post_apply.Options | None = None,
    failing: tuple[str, ...] = (),
    programs: tuple[str, ...] = ("ollama", "rclone"),
    gc_status: int = 0,
) -> tuple[tuple[str, ...], list[str]]:
    """Run the sequence and return the failed steps and what it ran."""
    runner = _Runner(failing)
    failed = post_apply.post_apply(
        tmp_path,
        options=options if options is not None else post_apply.Options(),
        run=runner,
        available=lambda name: name in programs,
        gc=lambda _root: gc_status,
    )
    return failed, runner.calls


def test_the_default_run_leaves_the_opt_in_steps_alone(
    tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Replica sync and VM setup are opt-in, so a plain apply refreshes configs."""
    failed, calls = _run(tmp_path)
    assert calls == ["svc", "ai", "vm-sync"]
    assert failed == ()
    out = capsys.readouterr().out
    assert "AI: post-apply AI model sync" in out
    assert "VM: post-apply VM config refresh" in out
    assert "GC: post-apply garbage collection" in out
    assert "replica sync" not in out
    assert "skipping" not in out
    assert "not applicable" not in out
    assert "running" not in out


def test_every_opted_in_step_runs(
    tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Asking for the replica sync and VM setup runs them instead of the refresh."""
    failed, calls = _run(
        tmp_path, options=post_apply.Options(replica_sync=True, vm_setup=True)
    )
    assert calls == ["svc", "ai", "replica-sync", "vm-setup"]
    assert failed == ()
    out = capsys.readouterr().out
    assert "replica sync: post-apply replica sync" in out
    assert "VM: post-apply VM provisioning: setup" in out
    assert "skipping" not in out
    assert "running" not in out


def test_missing_programs_fail_the_requested_steps(
    tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A requested step whose program is missing fails naming the recovery."""
    failed, calls = _run(
        tmp_path, options=post_apply.Options(replica_sync=True), programs=()
    )
    assert calls == ["svc", "vm-sync"]
    assert failed == ("ai", "replica-sync")
    captured = capsys.readouterr()
    assert (
        captured.out
        == "VM: post-apply VM config refresh\nGC: post-apply garbage collection\n"
    )
    assert captured.err == (
        "AI: warning: ollama not found in PATH, install ollama or pass --no-ai-sync\n"
        "replica sync: warning: rclone not found in PATH, install rclone or run "
        "without --replica-sync\n"
    )


def test_the_disabled_steps_do_no_work_and_print_nothing(
    tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """``--no-ai-sync`` and ``--no-vm-sync`` record nothing and print no skip line."""
    failed, calls = _run(
        tmp_path, options=post_apply.Options(no_ai_sync=True, no_vm_sync=True)
    )
    assert calls == ["svc"]
    assert failed == ()
    captured = capsys.readouterr()
    assert "AI" not in captured.out
    assert "VM" not in captured.out
    assert captured.err == ""


def test_a_disabled_model_sync_never_probes_ollama(
    tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """``--no-ai-sync`` with no ``ollama`` still converges and records no failure."""
    failed, calls = _run(
        tmp_path, options=post_apply.Options(no_ai_sync=True), programs=()
    )
    assert calls == ["svc", "vm-sync"]
    assert failed == ()
    captured = capsys.readouterr()
    assert "ollama" not in captured.out
    assert captured.err == ""


def test_a_failing_step_is_reported_and_the_rest_still_run(
    tmp_path: pathlib.Path,
) -> None:
    """One failure does not stop the sequence, which is the point of best effort."""
    failed, calls = _run(tmp_path, failing=("ai", "vm-sync"))
    assert calls == ["svc", "ai", "vm-sync"]
    assert failed == ("ai", "vm-sync")


def test_a_failed_verification_warns_and_never_fails_the_run(
    tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A failed verification warns without failing the run and is not recorded."""
    failed, _calls = _run(tmp_path, failing=("svc",))
    assert failed == ()
    err = capsys.readouterr().err
    assert err == (
        "svc: warning: svc failed: nucleus svc verify did not report all services "
        "active, rerun 'nucleus svc verify' or check the run log\n"
    )


def test_a_failed_optional_step_warns_once_naming_its_cause(
    tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """An optional refresh reports its cause once, at warning level, and is recorded."""
    failed, _calls = _run(tmp_path, failing=("ai",))
    assert failed == ("ai",)
    err = capsys.readouterr().err
    assert err == "AI: warning: AI failed: nucleus ai sync exited with an error\n"


def test_a_raising_step_is_one_warning_carrying_the_exception(
    tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A step that raises is reported once, and the sequence continues."""
    raised: list[str] = []

    def run(name: str, _repo_root: pathlib.Path) -> bool:
        """Raise for the model sync and succeed otherwise."""
        raised.append(name)
        if name == "ai":
            raise RuntimeError("gateway unreachable")
        return True

    failed = post_apply.post_apply(
        tmp_path,
        options=post_apply.Options(),
        run=run,
        available=lambda _name: True,
        gc=lambda _root: 0,
    )
    assert raised == ["svc", "ai", "vm-sync"]
    assert failed == ("ai",)
    assert capsys.readouterr().err == "AI: warning: AI failed: gateway unreachable\n"


def test_a_non_zero_collector_status_is_named(
    tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The collector's status is the only thing the sequence reads from it."""
    failed, _calls = _run(tmp_path, gc_status=7)
    assert failed == ("gc",)
    assert capsys.readouterr().err == (
        "GC: warning: GC failed: nucleus gc exited with status 7\n"
    )
