"""Tests for the ordered gc step roster, its inapplicable steps, and observable results."""

import io
import sys
import time
from collections.abc import Mapping, Sequence
from dataclasses import replace
from pathlib import Path

import pytest

from nucleus.core import output, process, stream
from nucleus.core.identity import Identity
from nucleus.core.progress import Progress
from nucleus_gc import artifacts, caches, console, context, logs, options, steps

"""Public API of this test module (empty)."""
__all__ = ()

"""The exact ordered step ids the roster must carry."""
EXPECTED = (
    "system-generations",
    "home-generations",
    "nix-artifacts",
    "store-gc",
    "store-dedupe",
    "user-pass",
    "wallpapers",
    "tool-caches",
    "git-cache",
    "ai-models",
    "sccache",
    "vm-artifacts",
    "logs",
    "journald",
    "scoop",
)

"""The exact ordered display names the apply roster must carry."""
APPLY_EXPECTED = (
    "system generations",
    "home generations",
    "Nix artifacts",
    "wallpapers",
    "tool caches",
    "git cache",
    "AI models",
    "sccache",
    "VM artifacts",
    "logs",
)

"""Every capability flag off, the base for a step-selecting test."""
_DISABLED = options.Options(
    tool_cache_gc=False,
    git_cache_gc=False,
    hm_gc=False,
    system_gc=False,
    nix_artifacts_gc=False,
    nix_gc=False,
    duperemove_gc=False,
    ollama_gc=False,
    sccache_gc=False,
    wallpaper_gc=False,
    vm_gc=False,
    scoop_gc=False,
    log_gc=False,
    journald_gc=False,
)


def _options(**overrides: bool) -> options.Options:
    """Return options with every capability flag off except ``overrides``."""
    return replace(_DISABLED, **overrides)


def _without_root(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep the suite on the plain user pass even when it runs as root."""
    monkeypatch.setattr(context, "is_root", lambda: False)


def _stub_step_leaves(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Replace every leaf the apply steps call with a no-op that succeeds."""
    profile = tmp_path / "profile"
    profile.write_text("", encoding="utf-8")
    monkeypatch.setattr(context, "system_profile", lambda: profile)
    monkeypatch.setattr(steps, "_hm_profile", lambda _home, _username: profile)
    monkeypatch.setattr(steps.nixgc, "expire_generations", lambda *_args, **_kw: 0)
    monkeypatch.setattr(steps.artifacts, "nix_build_symlinks", lambda *_args, **_kw: 0)
    monkeypatch.setattr(steps.wallpapers, "stale", lambda _root: 0)
    monkeypatch.setattr(steps.caches, "tool_caches", lambda: 0)
    monkeypatch.setattr(steps.gitcache, "sweep", lambda _home, **_kw: 0)
    monkeypatch.setattr(steps.caches, "ollama", lambda _root: 0)
    monkeypatch.setattr(steps.caches, "sccache", lambda: 0)
    monkeypatch.setattr(steps.artifacts, "vm_artifacts", lambda *_args, **_kw: 0)
    monkeypatch.setattr(steps.logs, "rotate_and_expire", lambda *_args, **_kw: 0)


def _apply_pass(
    tmp_path: Path,
    run: options.Options,
    roster: Sequence[steps.GcStep] = steps.APPLY_GC_STEPS,
) -> tuple[Identity, ...]:
    """Run an apply roster under a caller-owned progress, report, and stage."""
    progress = Progress(Identity("post-apply", "post-apply"), interval=60.0)
    try:
        return steps.run_steps(
            tmp_path,
            run,
            apply_steps=roster,
            progress=progress,
            report=stream.Report(frozenset({"post-apply"}), None),
            stage="post-apply",
            announce=False,
        )
    finally:
        progress.close()


def test_the_roster_is_the_exact_ordered_steps() -> None:
    """The roster keeps the stable kebab ids in pipeline order."""
    assert tuple(step.identity.id for step in steps.GC_STEPS) == EXPECTED


def test_the_apply_roster_is_the_ten_user_safe_steps() -> None:
    """Apply runs only the ten user-safe steps, in the roster's own order."""
    names = tuple(step.identity.name for step in steps.APPLY_GC_STEPS)
    assert names == APPLY_EXPECTED


def test_the_apply_roster_leaves_the_root_and_host_steps_to_standalone() -> None:
    """Store GC, dedupe, the user pass, journald, and Scoop stay standalone only."""
    roster = {step.identity.id for step in steps.APPLY_GC_STEPS}
    standalone = {step.identity.id for step in steps.GC_STEPS}
    assert roster.isdisjoint(
        {"store-gc", "store-dedupe", "user-pass", "journald", "scoop"}
    )
    assert roster < standalone


def test_every_display_name_is_a_natural_casing_display_name() -> None:
    """Each step identity passes the canonical validator and names one distinct step."""
    identities = tuple(step.identity for step in steps.GC_STEPS)
    for identity in identities:
        assert Identity(identity.id, identity.name) == identity
    names = tuple(identity.name for identity in identities)
    assert len(set(names)) == len(names)


def test_every_capability_flag_maps_to_a_step() -> None:
    """Every boolean capability flag names exactly one step, and vice versa."""
    declared = {
        field for _token, field, _value in options._BOOLEAN_FLAGS if field != "dry_run"
    }
    assert set(steps.FLAG_STEPS) == declared
    assert set(steps.FLAG_STEPS.values()) <= set(EXPECTED)
    for step in steps.GC_STEPS:
        for flag in step.flags:
            assert steps.FLAG_STEPS[flag] == step.identity.id


def test_a_disabled_flag_closes_its_step_without_running_it(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A disabled flag prints the step's done frame and never runs the body."""
    _without_root(monkeypatch)
    monkeypatch.setattr(
        caches, "sccache", lambda: pytest.fail("disabled step must not run")
    )
    assert steps.run_steps(tmp_path, _options()) == ()
    captured = capsys.readouterr()
    lines = captured.out.splitlines()
    assert not any("not applicable" in line for line in lines)
    assert any(line.startswith("✓ sccache done in ") for line in lines)
    assert any(line.startswith("✓ user pass done in ") for line in lines)
    assert lines[-1].startswith("GC: done in ")


def test_a_missing_profile_reports_a_no_op_under_the_step_label(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A missing profile says the step is a no-op and never says it skipped."""
    _without_root(monkeypatch)
    monkeypatch.setattr(context, "system_profile", lambda: None)
    monkeypatch.setattr(steps, "_hm_profile", lambda _home, _username: None)
    assert steps.run_steps(tmp_path, _options(system_gc=True, hm_gc=True)) == ()
    captured = capsys.readouterr()
    lines = captured.out.splitlines()
    assert (
        "system generations: no system profile is present, this step is a no-op"
        in lines
    )
    assert (
        "home generations: no Home Manager profile is present, this step is a no-op"
        in lines
    )
    for name in ("system generations", "home generations"):
        assert any(line.startswith(f"✓ {name} done in ") for line in lines)
    assert "skipping" not in captured.out
    assert "not applicable" not in captured.out


def test_a_host_without_journald_closes_its_step_without_running_it(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A host without journald closes the step and never vacuums anything."""
    _without_root(monkeypatch)
    monkeypatch.setattr(caches, "journald_available", lambda: False)
    monkeypatch.setattr(
        caches, "journald", lambda _expiry: pytest.fail("no journald step must run")
    )
    assert steps.run_steps(tmp_path, _options(journald_gc=True)) == ()
    lines = capsys.readouterr().out.splitlines()
    assert not any("not applicable" in line for line in lines)
    assert any(line.startswith("✓ journald done in ") for line in lines)


def test_scoop_closes_its_step_without_running_it_off_windows(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A host that is not Windows closes the step and never cleans Scoop."""
    _without_root(monkeypatch)
    monkeypatch.setattr(context, "is_windows", lambda: False)
    monkeypatch.setattr(caches, "scoop", lambda: pytest.fail("no Scoop step must run"))
    assert steps.run_steps(tmp_path, _options(scoop_gc=True)) == ()
    lines = capsys.readouterr().out.splitlines()
    assert not any("not applicable" in line for line in lines)
    assert any(line.startswith("✓ Scoop done in ") for line in lines)


def test_a_failing_step_does_not_stop_later_steps(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Failed steps print crosses, later steps still run, and the run exits 1."""
    _without_root(monkeypatch)
    later: list[str] = []
    monkeypatch.setattr(artifacts, "vm_artifacts", lambda _root, *, dry_run, data: 2)
    monkeypatch.setattr(logs, "rotate_and_expire", lambda _root, _flags, **_kw: 3)
    monkeypatch.setattr(caches, "journald_available", lambda: True)
    monkeypatch.setattr(caches, "journald", lambda expiry: later.append(expiry))
    result = steps.run_steps(
        tmp_path, _options(vm_gc=True, log_gc=True, journald_gc=True)
    )
    assert [identity.id for identity in result] == ["vm-artifacts", "logs"]
    assert later == ["7d"]
    captured = capsys.readouterr()
    lines = captured.out.splitlines()
    assert "✗ VM artifacts vm-artifacts exited 2" in lines
    assert "✗ logs logs exited 3" in lines
    assert any(line.startswith("✓ journald done in ") for line in lines)
    assert captured.err.splitlines()[-1] == (
        "GC: error: failed steps: VM artifacts, logs"
    )
    assert "GC: done" not in captured.out


def test_a_logs_gc_error_records_the_step_and_later_steps_run(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A GcError from the logs body fails that step instead of aborting the run."""
    _without_root(monkeypatch)
    later: list[str] = []

    def broken(_root: Path, _flags: options.Options, **_kw: object) -> int:
        """Raise the error a missing services registry root produces."""
        raise console.GcError("services registry unreadable")

    monkeypatch.setattr(logs, "rotate_and_expire", broken)
    monkeypatch.setattr(caches, "journald_available", lambda: True)
    monkeypatch.setattr(caches, "journald", lambda expiry: later.append(expiry) or 0)
    failed = steps.run_steps(tmp_path, _options(log_gc=True, journald_gc=True))
    assert [identity.id for identity in failed] == ["logs"]
    assert later == ["7d"]
    captured = capsys.readouterr()
    assert "logs: error: services registry unreadable" in captured.err.splitlines()
    assert captured.err.count("services registry unreadable") == 1
    assert any(
        line.startswith("✓ journald done in ") for line in captured.out.splitlines()
    )
    assert captured.err.splitlines()[-1] == "GC: error: failed steps: logs"


def test_a_child_status_other_than_one_still_records_its_identity(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A child status other than one still records the step that failed."""
    _without_root(monkeypatch)
    monkeypatch.setattr(logs, "rotate_and_expire", lambda _root, _flags, **_kw: 23)
    failed = steps.run_steps(tmp_path, _options(log_gc=True))
    assert [identity.id for identity in failed] == ["logs"]


def test_dry_run_lists_every_step_name_in_order(
    repo: Path,
    home: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A dry run lists every step, applicable or skipped, in roster order."""
    _without_root(monkeypatch)
    monkeypatch.setattr(context, "system_profile", lambda: None)
    monkeypatch.setattr(steps, "_hm_profile", lambda _home, _username: None)
    monkeypatch.setattr(context, "is_windows", lambda: False)
    monkeypatch.setattr(artifacts, "vm_artifacts", lambda _root, *, dry_run, data: 0)
    monkeypatch.setattr(caches, "journald_available", lambda: False)
    run = replace(
        _DISABLED,
        dry_run=True,
        tool_cache_gc=True,
        git_cache_gc=True,
        hm_gc=True,
        system_gc=True,
        nix_artifacts_gc=True,
        nix_gc=True,
        duperemove_gc=True,
        ollama_gc=True,
        sccache_gc=True,
        wallpaper_gc=True,
        vm_gc=True,
        scoop_gc=True,
        log_gc=True,
        journald_gc=True,
    )
    assert steps.run_steps(repo, run) == ()
    lines = capsys.readouterr().out.splitlines()
    positions = []
    for step in steps.GC_STEPS:
        name = step.identity.name
        positions.append(
            next(
                index
                for index, line in enumerate(lines)
                if line.startswith((f"{name}: ", f"✓ {name} done in "))
            )
        )
    assert positions == sorted(positions)
    assert len(set(positions)) == len(EXPECTED)
    assert lines[-1].startswith("GC: done in ")


def test_a_silent_child_heartbeats_under_the_step_name(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A silent long child writes a 15 second heartbeat named by the running step."""
    now = 0.0
    sink = io.StringIO()
    release = tmp_path / "release"
    real_sleep = time.sleep
    real_run = stream.run

    def advance(seconds: float) -> None:
        """Advance one spinner frame per poll and release the child on the beat."""
        nonlocal now
        now += 1.0 / output.SPINNER_HZ
        if not release.exists() and "15s, no output yet" in sink.getvalue():
            release.write_text("released", encoding="utf-8")
        real_sleep(0.001)

    def run(
        _argv: tuple[str, ...],
        *,
        display: stream.Display,
        label: str,
        reason: stream.HiddenReason | None = None,
        cwd: Path | None = None,
        env: Mapping[str, str] | None = None,
        watch: stream.LockWatch | None = None,
        merge: bool = False,
        check: bool = False,
        progress: Progress | None = None,
        report: stream.Report | None = None,
        stage: str = "",
    ) -> process.Completed:
        """Replace the child with a silent one that waits for the heartbeat."""
        del reason, cwd, env, watch, merge, check
        child = (
            sys.executable,
            "-u",
            "-c",
            (
                "import pathlib, time\n"
                "deadline = time.monotonic() + 20\n"
                f"while not pathlib.Path({str(release)!r}).exists() "
                "and time.monotonic() < deadline:\n"
                "    time.sleep(0.01)\n"
            ),
        )
        return real_run(
            child,
            display=display,
            label=label,
            progress=progress,
            report=report,
            stage=stage,
            out=sink,
            err=sink,
        )

    def make_progress(identity: Identity, *, live: bool = False) -> Progress:
        """Return one progress row driven by the fake clock."""
        return Progress(identity, clock=lambda: now, live=live)

    _without_root(monkeypatch)
    monkeypatch.setattr(steps, "Progress", make_progress)
    monkeypatch.setattr(stream.time, "monotonic", lambda: now)
    monkeypatch.setattr(stream.time, "sleep", advance)
    monkeypatch.setattr(output, "_is_terminal", lambda _stream: True)
    monkeypatch.setenv("NO_COLOR", "1")
    monkeypatch.setattr(caches, "journald_available", lambda: True)
    monkeypatch.setattr(steps.stream, "run", run)
    monkeypatch.setattr(sys, "stdout", sink)
    monkeypatch.setattr(sys, "stderr", sink)
    assert steps.run_steps(tmp_path, _options(journald_gc=True)) == ()
    written = sink.getvalue()
    assert "journald: 15s, no output yet" in written
    assert any(
        f"\r\x1b[K{frame} journald" in written for frame in output.UTF8_GLYPHS.spinner
    )
    assert "✓ journald done in " in written
    assert "GC: done in " in written


def test_an_apply_pass_frames_every_step_and_prints_no_summary(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """An apply pass frames each of the ten steps once and prints no summary."""
    _without_root(monkeypatch)
    _stub_step_leaves(monkeypatch, tmp_path)
    assert _apply_pass(tmp_path, options.Options()) == ()
    captured = capsys.readouterr()
    lines = captured.out.splitlines()
    for name in APPLY_EXPECTED:
        assert sum(line.startswith(f"✓ {name} done in ") for line in lines) == 1
    assert "not applicable" not in captured.out
    assert captured.err == ""
    assert not any(line.startswith("GC: ") for line in lines)


def test_an_apply_pass_returns_the_failed_step_and_keeps_going(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A failed step returns its identity, the next step runs, and nothing else prints."""
    _without_root(monkeypatch)
    _stub_step_leaves(monkeypatch, tmp_path)
    monkeypatch.setattr(steps.caches, "tool_caches", lambda: 2)
    failed = _apply_pass(tmp_path, options.Options())
    assert failed == (Identity("tool-caches", "tool caches"),)
    captured = capsys.readouterr()
    lines = captured.out.splitlines()
    assert sum(line.startswith("✗ tool caches ") for line in lines) == 1
    assert any(line.startswith("✓ sccache done in ") for line in lines)
    assert captured.err == ""
    assert not any(line.startswith("GC: ") for line in lines)


def test_an_apply_pass_never_defers_its_steps_to_a_root_scheduler(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An apply pass that runs as root still meets every step it owns."""
    monkeypatch.setattr(context, "is_root", lambda: True)
    monkeypatch.setenv("NUCLEUS_USERNAME", "admin")
    _stub_step_leaves(monkeypatch, tmp_path)
    called: list[str] = []
    monkeypatch.setattr(
        steps.caches, "tool_caches", lambda: called.append("tool caches") or 0
    )
    assert _apply_pass(tmp_path, options.Options()) == ()
    assert called == ["tool caches"]


def test_an_apply_pass_records_an_abandoning_step_the_standalone_run_raises(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """An abandoning step returns its identity for apply and unwinds standalone."""
    _without_root(monkeypatch)
    _stub_step_leaves(monkeypatch, tmp_path)

    def abandon() -> int:
        """Write one error line the way a step that gives up does."""
        console.error("no sccache cache root")

    monkeypatch.setattr(steps.caches, "sccache", abandon)
    assert _apply_pass(tmp_path, options.Options()) == (Identity("sccache", "sccache"),)
    assert capsys.readouterr().err == "sccache: error: no sccache cache root\n"
    with pytest.raises(console.GcError, match="no sccache cache root"):
        steps.run_steps(tmp_path, _options(sccache_gc=True))


def test_an_apply_pass_records_an_unreported_gc_error_and_runs_the_next(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A leaf GcError fails its step and lets the following step run."""
    _without_root(monkeypatch)
    ran: list[str] = []

    def broken(_ctx: steps.StepContext) -> int:
        """Raise the unreported error a leaf that did not report gives."""
        raise console.GcError("leaf refused")

    def following(_ctx: steps.StepContext) -> int:
        """Record that the next step ran."""
        ran.append("following")
        return 0

    roster = (
        steps.GcStep(Identity("broken-step", "broken step"), (), broken),
        steps.GcStep(Identity("following-step", "following step"), (), following),
    )
    failed = _apply_pass(tmp_path, _options(), roster)
    assert failed == (Identity("broken-step", "broken step"),)
    assert ran == ["following"]
    assert capsys.readouterr().err == "broken step: error: leaf refused\n"


def test_an_apply_pass_records_an_unexpected_exception_and_runs_the_next(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A non-GcError exception fails its step and lets the following step run."""
    _without_root(monkeypatch)
    ran: list[str] = []

    def broken(_ctx: steps.StepContext) -> int:
        """Raise the unexpected error an unprepared leaf can produce."""
        raise RuntimeError("leaf crashed")

    def following(_ctx: steps.StepContext) -> int:
        """Record that the next step ran."""
        ran.append("following")
        return 0

    roster = (
        steps.GcStep(Identity("broken-step", "broken step"), (), broken),
        steps.GcStep(Identity("following-step", "following step"), (), following),
    )
    failed = _apply_pass(tmp_path, _options(), roster)
    assert failed == (Identity("broken-step", "broken step"),)
    assert ran == ["following"]
    assert capsys.readouterr().err == "broken step: error: RuntimeError: leaf crashed\n"
