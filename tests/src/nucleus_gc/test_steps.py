"""Tests for the ordered gc step roster, skip policy, and observable results."""

import io
import sys
import time
from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path

import pytest

from nucleus.core import output, process, stream
from nucleus.core.identity import Identity
from nucleus.core.progress import Progress
from nucleus_gc import artifacts, caches, context, logs, options, steps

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


def test_the_roster_is_the_exact_ordered_steps() -> None:
    """The roster keeps the stable kebab ids in pipeline order."""
    assert tuple(step.identity.id for step in steps.GC_STEPS) == EXPECTED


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


def test_a_disabled_flag_skips_its_step(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A disabled flag prints the not-applicable line and never runs the body."""
    _without_root(monkeypatch)
    monkeypatch.setattr(
        caches, "sccache", lambda: pytest.fail("disabled step must not run")
    )
    assert steps.run_steps(tmp_path, _options()) == 0
    captured = capsys.readouterr()
    assert "sccache: not applicable (--no-sccache-gc)" in captured.out.splitlines()
    assert not any("✓ sccache" in line for line in captured.out.splitlines())
    assert (
        "user pass: not applicable (not the root scheduler)"
        in captured.out.splitlines()
    )
    assert captured.out.splitlines()[-1].startswith("GC: done in ")


def test_existing_skip_wording_keeps_the_step_label(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A missing profile prints its existing skip line under the step name."""
    _without_root(monkeypatch)
    monkeypatch.setattr(context, "system_profile", lambda: None)
    assert steps.run_steps(tmp_path, _options(system_gc=True)) == 0
    lines = capsys.readouterr().out.splitlines()
    assert (
        "system generations: no system profile found, skipping system generation expiry"
        in lines
    )
    assert any(line.startswith("✓ system generations done in ") for line in lines)


def test_a_host_without_journald_reports_its_step_not_applicable(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A host without journald prints a skip line and no success frame."""
    _without_root(monkeypatch)
    monkeypatch.setattr(caches, "journald_available", lambda: False)
    assert steps.run_steps(tmp_path, _options(journald_gc=True)) == 0
    lines = capsys.readouterr().out.splitlines()
    assert "journald: not applicable (journald unavailable)" in lines
    assert not any(line.startswith(("✓ journald", "✗ journald")) for line in lines)


def test_scoop_reports_not_applicable_off_windows(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A host that is not Windows prints a skip line and no success frame."""
    _without_root(monkeypatch)
    monkeypatch.setattr(context, "is_windows", lambda: False)
    assert steps.run_steps(tmp_path, _options(scoop_gc=True)) == 0
    lines = capsys.readouterr().out.splitlines()
    assert "Scoop: not applicable (Windows only)" in lines
    assert not any(line.startswith(("✓ Scoop", "✗ Scoop")) for line in lines)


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
    assert result == 1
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


def test_any_failed_step_exits_one_not_the_child_status(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A child status other than one still yields the run's own exit code one."""
    _without_root(monkeypatch)
    monkeypatch.setattr(logs, "rotate_and_expire", lambda _root, _flags, **_kw: 23)
    assert steps.run_steps(tmp_path, _options(log_gc=True)) == 1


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
    assert steps.run_steps(repo, run) == 0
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
    assert steps.run_steps(tmp_path, _options(journald_gc=True)) == 0
    written = sink.getvalue()
    assert "journald: 15s, no output yet" in written
    assert any(
        f"\r\x1b[K{frame} journald" in written for frame in output.UTF8_GLYPHS.spinner
    )
    assert "✓ journald done in " in written
    assert "GC: done in " in written
