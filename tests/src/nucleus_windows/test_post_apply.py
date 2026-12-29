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
    manual: bool = False,
) -> tuple[tuple[str, ...], list[str]]:
    """Run the sequence and return what it reported and what it ran."""
    runner = _Runner(failing)
    manual_path = tmp_path / "MANUAL.md"
    if manual:
        manual_path.write_text("# manual\n")
    incomplete = post_apply.post_apply(
        tmp_path,
        options=options if options is not None else post_apply.Options(),
        run=runner,
        available=lambda name: name in programs,
        gc=lambda _root: gc_status,
        manual_path=manual_path if manual else None,
    )
    return incomplete, runner.calls


def test_the_default_run_skips_the_two_opt_in_steps(
    tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Replica sync and VM setup are opt-in, so a plain apply refreshes configs."""
    incomplete, calls = _run(tmp_path)
    assert calls == ["svc", "ai", "vm-sync"]
    assert incomplete == ("replica-sync",)
    out = capsys.readouterr().out
    assert "ai: post-apply AI model sync" in out
    assert "vm-sync: post-apply VM config refresh" in out
    assert "gc: post-apply garbage collection" in out
    assert "running" not in out


def test_every_opted_in_step_runs(
    tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Asking for the replica sync and VM setup runs them instead of the refresh."""
    incomplete, calls = _run(
        tmp_path, options=post_apply.Options(replica_sync=True, vm_setup=True)
    )
    assert calls == ["svc", "ai", "replica-sync", "vm-setup"]
    assert incomplete == ()
    out = capsys.readouterr().out
    assert "replica-sync: post-apply replica sync" in out
    assert "vm-setup: post-apply VM provisioning (setup)" in out
    assert "running" not in out


def test_missing_programs_skip_their_steps(tmp_path: pathlib.Path) -> None:
    """A host with neither runtime still converges everything else."""
    incomplete, calls = _run(
        tmp_path, options=post_apply.Options(replica_sync=True), programs=()
    )
    assert calls == ["svc", "vm-setup"] or calls == ["svc", "vm-sync"]
    assert "ai" in incomplete
    assert "replica-sync" in incomplete


def test_the_flags_skip_their_steps(tmp_path: pathlib.Path) -> None:
    """Both skip flags are honoured without probing."""
    incomplete, calls = _run(
        tmp_path, options=post_apply.Options(no_ai_sync=True, no_vm_sync=True)
    )
    assert calls == ["svc"]
    assert incomplete == ("ai", "replica-sync", "vm-sync")


def test_a_failing_step_is_reported_and_the_rest_still_run(
    tmp_path: pathlib.Path,
) -> None:
    """One failure does not stop the sequence, which is the point of best-effort."""
    incomplete, calls = _run(tmp_path, failing=("ai", "vm-sync"))
    assert calls == ["svc", "ai", "vm-sync"]
    assert incomplete == ("ai", "replica-sync", "vm-sync")


def test_a_raising_step_is_a_warning(tmp_path: pathlib.Path) -> None:
    """A step that raises is reported, and the sequence continues."""
    raised: list[str] = []

    def run(name: str, _repo_root: pathlib.Path) -> bool:
        """Raise for the model sync and succeed otherwise."""
        raised.append(name)
        if name == "ai":
            raise RuntimeError("gateway unreachable")
        return True

    incomplete = post_apply.post_apply(
        tmp_path,
        options=post_apply.Options(),
        run=run,
        available=lambda _name: True,
        gc=lambda _root: 0,
    )
    assert raised == ["svc", "ai", "vm-sync"]
    # A raised step counts as incomplete, exactly as a false answer does.
    assert incomplete == ("ai", "replica-sync")


def test_a_non_zero_collector_status_is_reported(tmp_path: pathlib.Path) -> None:
    """The collector's status is the only thing the sequence reads from it."""
    incomplete, _calls = _run(tmp_path, gc_status=1)
    assert "gc" in incomplete


def test_the_manual_is_printed_when_present(
    tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The manual display is bracketed, so it is not mistaken for apply output."""
    _run(tmp_path, manual=True)
    printed = capsys.readouterr().out.splitlines()
    assert printed[-3:] == [
        post_apply._MANUAL_HEADING,
        "# manual",
        post_apply._MANUAL_FOOTING,
    ]


def test_no_manual_prints_nothing(
    tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A host without the file prints no empty section."""
    _run(tmp_path)
    printed = capsys.readouterr().out
    assert post_apply._MANUAL_HEADING not in printed
    assert post_apply._MANUAL_FOOTING not in printed
