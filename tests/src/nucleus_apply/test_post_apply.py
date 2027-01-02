"""Tests for the post-apply steps: order, best-effort failures, and the log."""

import sys
from pathlib import Path

import pytest

from nucleus.core import process, stream
from nucleus.core.command import command_argv
from nucleus.core.identity import Identity
from nucleus.core.progress import Progress
from nucleus_apply import console, post_apply, stages
from nucleus_gc import console as gc_console
from nucleus_gc import steps as gc_steps

"""Public API of this test module (empty)."""
__all__ = ()

"""The display names every apply GC step prints its own result line under."""
_GC_NAMES = (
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


@pytest.fixture(autouse=True)
def _stubbed_gc_leaves(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Replace every apply GC step leaf with a no-op that succeeds."""
    profile = tmp_path / "profile"
    profile.write_text("", encoding="utf-8")
    monkeypatch.setattr(gc_steps.context, "system_profile", lambda: profile)
    monkeypatch.setattr(gc_steps, "_hm_profile", lambda _home, _username: profile)
    monkeypatch.setattr(gc_steps.nixgc, "expire_generations", lambda *_a, **_k: 0)
    monkeypatch.setattr(gc_steps.artifacts, "nix_build_symlinks", lambda *_a, **_k: 0)
    monkeypatch.setattr(gc_steps.wallpapers, "stale", lambda _root: 0)
    monkeypatch.setattr(gc_steps.caches, "tool_caches", lambda: 0)
    monkeypatch.setattr(gc_steps.gitcache, "sweep", lambda _home, **_k: 0)
    monkeypatch.setattr(gc_steps.caches, "ollama", lambda _root: 0)
    monkeypatch.setattr(gc_steps.caches, "sccache", lambda: 0)
    monkeypatch.setattr(gc_steps.artifacts, "vm_artifacts", lambda *_a, **_k: 0)
    monkeypatch.setattr(gc_steps.logs, "rotate_and_expire", lambda *_a, **_k: 0)


def _result(status: int = 0) -> process.Completed:
    """Return a completed result with the given exit status."""
    return process.Completed(argv=(), returncode=status, stdout="", stderr="")


def _script(root: Path, name: str) -> Path:
    """Create an executable step script at ``<root>/scripts/<name>``."""
    script = root / "scripts" / name
    script.parent.mkdir(parents=True, exist_ok=True)
    script.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    script.chmod(0o755)
    return script


def test_absent_scripts_do_not_skip_a_step(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Without scripts on disk, every enabled step still delegates."""
    monkeypatch.setattr(post_apply.shutil, "which", lambda name: "/usr/bin/tool")
    recorded: list[tuple[str, ...]] = []

    def fake_run(argv: tuple[str, ...], **options: object) -> process.Completed:
        """Record the delegated argv and succeed."""
        recorded.append(argv)
        return _result()

    monkeypatch.setattr(post_apply.stream, "run", fake_run)
    outcome = post_apply.run(tmp_path)
    assert outcome.ok is True
    assert outcome.failed == ()
    assert recorded == [
        command_argv(tmp_path / "src", "ai", "sync"),
        command_argv(tmp_path / "src", "vm", "sync"),
    ]
    out = capsys.readouterr().out
    assert "not found at" not in out
    assert "AI: post-apply AI model sync" in out
    assert "VM: post-apply VM config refresh: sync" in out
    for name in _GC_NAMES:
        assert out.count(f"✓ {name} done in ") == 1
    assert "GC:" not in out
    assert "✓ replica sync done in " in out
    assert "skipping" not in out
    assert "not applicable" not in out
    assert "running" not in out


def test_a_failed_step_prints_one_cross_and_no_warning(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A failing refresh records its own step identity once and never raises."""
    monkeypatch.setattr(post_apply.shutil, "which", lambda name: "/usr/bin/tool")
    monkeypatch.setattr(post_apply.stream, "run", lambda argv, **o: _result(1))
    outcome = post_apply.run(tmp_path)
    assert outcome.ok is False
    assert outcome.failed == (stages.AI, stages.VM)
    captured = capsys.readouterr()
    assert captured.err == ""
    assert "✗ AI failed after " in captured.out
    assert "✗ VM failed after " in captured.out
    assert "✗ GC" not in captured.out


def test_a_failed_vm_step_records_the_step_without_a_second_warning(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A failed VM child records the step identity without a duplicate warning."""

    def fail_vm(_root: Path, argv: tuple[str, ...], **_options: object) -> bool:
        """Answer the status a failing VM child reports and succeed elsewhere."""
        return "vm" not in argv

    monkeypatch.setattr(post_apply, "_run_child", fail_vm)
    outcome = post_apply.run(tmp_path, vm_sync=True, ai_sync=False)
    assert outcome.ok is False
    assert [step.name for step in outcome.failed] == ["VM"]
    assert "vm failed: nucleus vm sync" not in capsys.readouterr().err


def test_a_vm_child_that_cannot_spawn_records_the_step_and_runs_gc(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A VM probe error while starting is recorded and later GC steps still run."""
    monkeypatch.setattr(post_apply.shutil, "which", lambda name: "/usr/bin/tool")

    def fake_run(argv: tuple[str, ...], **options: object) -> process.Completed:
        """Fail the VM child by raising, and succeed every other child."""
        if "vm" in argv:
            raise OSError("cannot spawn the VM child")
        return _result()

    monkeypatch.setattr(post_apply.stream, "run", fake_run)
    outcome = post_apply.run(tmp_path, ai_sync=False, vm_sync=True)
    assert outcome.ok is False
    assert outcome.failed == (stages.VM,)
    out = capsys.readouterr().out
    assert "✗ VM cannot start the VM child: cannot spawn the VM child" in out
    assert out.index("✗ VM cannot start the VM child") < out.index("✓ logs done in ")


def test_a_successful_post_apply_run_prints_one_result_per_step(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Every enabled step closes with one tick and no duplicate warning line."""
    monkeypatch.setattr(post_apply.shutil, "which", lambda name: "/usr/bin/tool")
    monkeypatch.setattr(post_apply.stream, "run", lambda argv, **o: _result())
    outcome = post_apply.run(tmp_path, replica_sync=True)
    assert outcome.ok is True
    assert outcome.failed == ()
    captured = capsys.readouterr()
    for name in ("Jellyfin", "AI", "replica sync", "VM", *_GC_NAMES):
        assert captured.out.count(f"✓ {name} done in ") == 1
        assert f"✗ {name} failed after " not in captured.out
    assert "GC:" not in captured.out
    assert "skipping" not in captured.out
    assert "not applicable" not in captured.out
    assert captured.err == ""


def test_steps_run_in_order(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Each step runs once, in the declared order."""
    monkeypatch.setattr(post_apply.shutil, "which", lambda name: "/usr/bin/tool")
    recorded: list[tuple[str, ...]] = []

    def fake_run(argv: tuple[str, ...], **options: object) -> process.Completed:
        """Record which command ran."""
        recorded.append(argv)
        return _result()

    monkeypatch.setattr(post_apply.stream, "run", fake_run)
    outcome = post_apply.run(tmp_path, replica_sync=True)
    assert outcome.ok is True
    assert recorded == [
        command_argv(tmp_path / "src", "ai", "sync"),
        command_argv(tmp_path / "src", "cloud", "sync"),
        command_argv(tmp_path / "src", "vm", "sync"),
    ]
    out = capsys.readouterr().out
    assert "AI: post-apply AI model sync" in out
    assert "replica sync: post-apply replica sync" in out
    assert "VM: post-apply VM config refresh: sync" in out
    assert "GC:" not in out
    assert "running" not in out


def test_vm_setup_replaces_the_sync_step(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """``--vm-setup`` provisions the VMs and skips the config refresh."""
    seen: list[tuple[str, ...]] = []
    monkeypatch.setattr(
        post_apply.stream, "run", lambda argv, **o: seen.append(argv) or _result()
    )
    post_apply.run(tmp_path, ai_sync=False, vm_setup=True)
    assert seen == [
        command_argv(tmp_path / "src", "vm", "setup", "--accept-gsi-license"),
    ]
    out = capsys.readouterr().out
    assert "VM: post-apply VM provisioning: setup" in out
    assert "running" not in out


def test_the_default_run_closes_every_step_with_a_done_result(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every post-apply step closes with a tick, the replica sync included."""
    monkeypatch.setattr(post_apply.shutil, "which", lambda name: "/usr/bin/tool")
    recorded: list[tuple[str, ...]] = []
    monkeypatch.setattr(
        post_apply.stream, "run", lambda argv, **o: recorded.append(argv) or _result()
    )
    outcome = post_apply.run(tmp_path)
    assert outcome.ok is True
    assert command_argv(tmp_path / "src", "cloud", "sync") not in recorded
    out = capsys.readouterr().out
    for name in ("Jellyfin", "AI", "replica sync", "VM", *_GC_NAMES):
        assert out.count(f"✓ {name} done in ") == 1
    assert "GC:" not in out
    assert "skipping" not in out
    assert "not applicable" not in out
    assert "--replica-sync" not in out


def test_disabled_syncs_still_close_with_a_done_result(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """``--no-ai-sync`` and ``--no-vm-sync`` do no work and print no skip line."""
    monkeypatch.setattr(post_apply.shutil, "which", lambda name: None)
    recorded: list[tuple[str, ...]] = []
    monkeypatch.setattr(
        post_apply.stream, "run", lambda argv, **o: recorded.append(argv) or _result()
    )
    outcome = post_apply.run(tmp_path, ai_sync=False, vm_sync=False)
    assert outcome.ok is True
    assert recorded == []
    out = capsys.readouterr().out
    for name in ("AI", "replica sync", "VM"):
        assert out.count(f"✓ {name} done in ") == 1
    assert "skipping" not in out
    assert "not applicable" not in out
    assert "--no-ai-sync" not in out
    assert "--no-vm-sync" not in out


def test_a_disabled_model_sync_never_probes_ollama(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """``--no-ai-sync`` with no ``ollama`` still succeeds and prints done."""
    monkeypatch.setattr(post_apply.shutil, "which", lambda name: None)
    monkeypatch.setattr(post_apply.stream, "run", lambda argv, **o: _result())
    outcome = post_apply.run(tmp_path, ai_sync=False)
    assert outcome.ok is True
    assert outcome.failed == ()
    out = capsys.readouterr().out
    assert out.count("✓ AI done in ") == 1
    assert "ollama" not in out


def test_a_requested_model_sync_without_ollama_fails_its_step(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A requested model sync with no ``ollama`` fails naming the recovery."""
    monkeypatch.setattr(post_apply.shutil, "which", lambda name: None)
    recorded: list[tuple[str, ...]] = []
    monkeypatch.setattr(
        post_apply.stream, "run", lambda argv, **o: recorded.append(argv) or _result()
    )
    outcome = post_apply.run(tmp_path)
    assert outcome.ok is False
    assert outcome.failed == (stages.AI,)
    assert command_argv(tmp_path / "src", "ai", "sync") not in recorded
    out = capsys.readouterr().out
    assert "✗ AI ollama not found in PATH, install ollama or pass --no-ai-sync" in out
    assert "skipping" not in out


def test_a_requested_replica_sync_without_rclone_fails_its_step(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A requested replica sync with no ``rclone`` fails naming the recovery."""
    monkeypatch.setattr(
        post_apply.shutil,
        "which",
        lambda name: "/usr/bin/tool" if name == "ollama" else None,
    )
    recorded: list[tuple[str, ...]] = []
    monkeypatch.setattr(
        post_apply.stream, "run", lambda argv, **o: recorded.append(argv) or _result()
    )
    outcome = post_apply.run(tmp_path, replica_sync=True)
    assert outcome.ok is False
    assert outcome.failed == (stages.REPLICA_SYNC,)
    assert recorded == [
        command_argv(tmp_path / "src", "ai", "sync"),
        command_argv(tmp_path / "src", "vm", "sync"),
    ]
    out = capsys.readouterr().out
    assert (
        "✗ replica sync rclone not found in PATH, install rclone or run without "
        "--replica-sync" in out
    )
    assert "skipping" not in out


def test_a_required_post_apply_step_is_never_downgraded(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A Jellyfin convergence the server refused records its step without a second line."""

    def fail(_root: Path, **kwargs: object) -> None:
        """Raise the reported failure the convergence already diagnosed."""
        raise console.ApplyError("no Jellyfin account is declared", reported=True)

    monkeypatch.setattr(post_apply.jellyfin, "sync", fail)
    monkeypatch.setattr(post_apply.shutil, "which", lambda name: "/usr/bin/tool")
    monkeypatch.setattr(post_apply.stream, "run", lambda argv, **o: _result())
    outcome = post_apply.run(tmp_path, ai_sync=False, vm_sync=False)
    assert outcome.ok is False
    assert outcome.failed == (stages.JELLYFIN,)
    assert capsys.readouterr().err == ""


def test_every_failed_step_carries_its_step_identity(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Each failed step records the identity its result line named."""

    def fail(_root: Path, **kwargs: object) -> None:
        """Raise the reported failure the convergence already diagnosed."""
        raise console.ApplyError("no Jellyfin account is declared", reported=True)

    monkeypatch.setattr(post_apply.jellyfin, "sync", fail)
    monkeypatch.setattr(post_apply.shutil, "which", lambda name: "/usr/bin/tool")
    monkeypatch.setattr(post_apply.stream, "run", lambda argv, **o: _result(1))
    outcome = post_apply.run(tmp_path, replica_sync=True, vm_setup=True)
    assert outcome.failed == (
        stages.JELLYFIN,
        stages.AI,
        stages.REPLICA_SYNC,
        stages.VM,
    )
    assert [step.name for step in outcome.failed] == [
        "Jellyfin",
        "AI",
        "replica sync",
        "VM",
    ]


def test_an_unreported_jellyfin_failure_still_reaches_the_run(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A Jellyfin failure that wrote no line is raised instead of being swallowed."""

    def fail(_root: Path, **kwargs: object) -> None:
        """Raise the failure before any line reports it."""
        raise console.ApplyError("no Jellyfin account is declared")

    monkeypatch.setattr(post_apply.jellyfin, "sync", fail)
    with pytest.raises(console.ApplyError, match="no Jellyfin account is declared"):
        post_apply.run(tmp_path, ai_sync=False, vm_sync=False)
    assert capsys.readouterr().err == ""


def test_the_jellyfin_step_receives_the_apply_sudo_prefix(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The apply sudo prefix reaches the Jellyfin reset reader."""
    seen: list[object] = []
    monkeypatch.setattr(
        post_apply.jellyfin,
        "sync",
        lambda root, **kwargs: seen.append(kwargs.get("sudo_prefix")),
    )
    monkeypatch.setattr(post_apply.shutil, "which", lambda name: "/usr/bin/tool")
    monkeypatch.setattr(post_apply.stream, "run", lambda argv, **o: _result())
    post_apply.run(tmp_path, ai_sync=False, vm_sync=False, sudo_prefix=("sudo", "-n"))
    assert seen == [("sudo", "-n")]


def test_the_apply_gc_steps_receive_the_apply_sudo_prefix(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The apply sudo prefix reaches the GC pipeline options."""
    seen: list[object] = []
    monkeypatch.setattr(
        post_apply.gc_steps,
        "run_steps",
        lambda root, options, **kwargs: (
            seen.append(kwargs.get("sudo_prefix", ("missing",))) or ()
        ),
    )
    monkeypatch.setattr(post_apply.jellyfin, "sync", lambda *_a, **_k: None)
    outcome = post_apply.run(
        tmp_path, ai_sync=False, vm_sync=False, sudo_prefix=("sudo", "-n")
    )
    assert outcome.ok is True
    assert seen == [("sudo", "-n")]


def test_the_jellyfin_sync_runs_first(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The Jellyfin step converges before any refresh that depends on it."""
    order: list[str] = []
    monkeypatch.setattr(
        post_apply.jellyfin,
        "sync",
        lambda root, **kwargs: order.append(f"jellyfin:{root.name}"),
    )
    monkeypatch.setattr(post_apply.shutil, "which", lambda name: "/usr/bin/tool")
    monkeypatch.setattr(
        post_apply.stream,
        "run",
        lambda argv, **o: order.append(" ".join(argv[:2])) or _result(),
    )
    post_apply.run(tmp_path)
    assert order[:1] == [f"jellyfin:{tmp_path.name}"]
    assert len(order) == 3


@pytest.mark.parametrize("body", ["manual body\n", "manual body"])
def test_the_manual_prints_only_its_body(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    body: str,
) -> None:
    """The dispatched manual prints its body with no rules of its own."""
    manual = tmp_path / "src" / "nucleus_macos" / "host" / "MANUAL.md"
    manual.parent.mkdir(parents=True)
    manual.write_text(body, encoding="utf-8")
    post_apply.manual(tmp_path, "MacBook")
    out = capsys.readouterr().out
    assert out == "manual body\n"
    assert "━" not in out


def test_an_empty_manual_prints_nothing(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """An empty manual prints no body."""
    manual = tmp_path / "src" / "nucleus_macos" / "host" / "MANUAL.md"
    manual.parent.mkdir(parents=True)
    manual.write_text("", encoding="utf-8")
    post_apply.manual(tmp_path, "MacBook")
    assert capsys.readouterr().out == ""


def test_a_missing_manual_prints_nothing(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A host without a manual file prints nothing."""
    post_apply.manual(tmp_path, "MacBook")
    assert capsys.readouterr().out == ""


def test_each_post_apply_step_prints_its_result_line(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Every post-apply step that runs closes with its elapsed result line."""
    monkeypatch.setattr(post_apply.shutil, "which", lambda name: "/usr/bin/tool")
    monkeypatch.setattr(post_apply.stream, "run", lambda argv, **o: _result())
    outcome = post_apply.run(tmp_path, ai_sync=False, vm_sync=False)
    assert outcome.ok is True
    out = capsys.readouterr().out
    assert "✓ Jellyfin done in " in out
    for name in _GC_NAMES:
        assert out.count(f"✓ {name} done in ") == 1
    assert "GC:" not in out


def test_a_failed_post_apply_step_prints_a_cross_result(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A failed step prints its cross result and the next step still runs."""
    monkeypatch.setattr(post_apply.shutil, "which", lambda name: "/usr/bin/tool")
    monkeypatch.setattr(post_apply.stream, "run", lambda argv, **o: _result(1))
    outcome = post_apply.run(tmp_path, ai_sync=True, vm_sync=True)
    assert outcome.ok is False
    out = capsys.readouterr().out
    assert "✗ AI failed after " in out
    assert "✗ VM failed after " in out
    assert "✗ GC" not in out


def test_a_post_apply_step_gets_the_stage_progress(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every post-apply step forwards the stage progress to its children."""
    seen: list[object] = []
    monkeypatch.setattr(
        post_apply.jellyfin,
        "sync",
        lambda root, **kwargs: seen.append(kwargs.get("progress")),
    )
    monkeypatch.setattr(post_apply.shutil, "which", lambda name: "/usr/bin/tool")
    monkeypatch.setattr(
        post_apply.stream,
        "run",
        lambda argv, **options: seen.append(options.get("progress")) or _result(),
    )
    stage_progress = Progress(Identity("post-apply", "post-apply"), interval=60.0)
    post_apply.run(tmp_path, report=None, progress=stage_progress)
    assert seen
    assert all(entry is stage_progress for entry in seen)


def test_every_step_uses_the_shared_report_and_stage(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every step runs through the shared report with no per-step log file."""
    report = stream.Report(frozenset({"post-apply"}), tmp_path / "apply.log")
    seen: list[dict[str, object]] = []

    def fake_run(argv: tuple[str, ...], **options: object) -> process.Completed:
        """Record the report and stage each step received."""
        seen.append(options)
        return _result()

    for name in ("ai.sh",):
        _script(tmp_path, name)
    monkeypatch.setattr(post_apply.shutil, "which", lambda name: "/usr/bin/tool")
    monkeypatch.setattr(post_apply.stream, "run", fake_run)
    post_apply.run(tmp_path, report=report)
    assert len(seen) == 2
    for options in seen:
        assert options["report"] is report
        assert options["stage"] == "post-apply"
        assert "log" not in options
        assert options["merge"] is True
        assert options["display"] is stream.Display.LIVE
        assert options["label"] == ""


def test_the_passed_stage_reaches_every_post_apply_step(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The run's stage reaches the Jellyfin sync and every child step."""
    seen: list[object] = []

    def fake_sync(_root: Path, **kwargs: object) -> None:
        """Record the stage the Jellyfin sync received."""
        seen.append(kwargs.get("stage"))

    def fake_run(argv: tuple[str, ...], **options: object) -> process.Completed:
        """Record the stage each child received and succeed."""
        del argv
        seen.append(options.get("stage"))
        return _result()

    report = stream.Report(frozenset({"apply"}), tmp_path / "apply.log")
    monkeypatch.setattr(post_apply.jellyfin, "sync", fake_sync)
    monkeypatch.setattr(post_apply.shutil, "which", lambda name: "/usr/bin/tool")
    monkeypatch.setattr(post_apply.stream, "run", fake_run)
    outcome = post_apply.run(
        tmp_path,
        replica_sync=True,
        report=report,
        stage="apply",
    )
    assert outcome.ok is True
    assert seen and set(seen) == {"apply"}


def test_a_nucleus_child_line_carries_only_its_own_label(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A nucleus step's whole line reaches the console with its own label alone."""
    assert post_apply._run_child(
        tmp_path,
        (sys.executable, "-c", "print('ai: sync completed')"),
        report=None,
        stage=stages.POST_APPLY.id,
        progress=None,
    )
    assert capsys.readouterr().out == "ai: sync completed\n"


def test_the_apply_gc_steps_print_one_result_each_and_no_gc_outer_step(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Each apply GC step closes its own frame and no outer GC step prints."""
    monkeypatch.setattr(post_apply.shutil, "which", lambda name: "/usr/bin/tool")
    monkeypatch.setattr(post_apply.stream, "run", lambda argv, **o: _result())
    outcome = post_apply.run(tmp_path)
    assert outcome.ok is True
    out = capsys.readouterr().out
    for name in _GC_NAMES:
        assert out.count(f"✓ {name} done in ") == 1
    assert "✓ GC done in " not in out
    assert "post-apply garbage collection" not in out
    assert not any(f"✗ {name}" in out for name in _GC_NAMES)


def test_the_apply_gc_steps_run_after_the_refreshes_in_roster_order(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Jellyfin, AI, replica sync, and VM run before the ten GC steps in order."""
    monkeypatch.setattr(post_apply.shutil, "which", lambda name: "/usr/bin/tool")
    monkeypatch.setattr(post_apply.stream, "run", lambda argv, **o: _result())
    assert post_apply.run(tmp_path, replica_sync=True).ok is True
    out = capsys.readouterr().out
    expected = ("Jellyfin", "AI", "replica sync", "VM", *_GC_NAMES)
    positions = [out.index(f"✓ {name} done in ") for name in expected]
    assert positions == sorted(positions)
    assert len(set(positions)) == len(expected)


def test_the_apply_gc_roster_is_the_ten_user_safe_identities() -> None:
    """The apply GC roster is the ten user-safe steps, in the roster's own order."""
    assert tuple(step.identity.name for step in gc_steps.APPLY_GC_STEPS) == _GC_NAMES


def test_a_failed_gc_step_prints_one_cross_and_the_run_names_it(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A failing GC step prints one cross, the next step runs, and the run names it."""
    monkeypatch.setattr(post_apply.shutil, "which", lambda name: "/usr/bin/tool")
    monkeypatch.setattr(post_apply.stream, "run", lambda argv, **o: _result())
    monkeypatch.setattr(gc_steps.caches, "tool_caches", lambda: 2)
    outcome = post_apply.run(tmp_path, ai_sync=False, vm_sync=False)
    assert outcome.ok is False
    assert outcome.failed == (Identity("tool-caches", "tool caches"),)
    captured = capsys.readouterr()
    assert captured.out.count("✗ tool caches ") == 1
    assert "✓ sccache done in " in captured.out
    assert "failed steps" not in captured.err
    assert "GC:" not in captured.out


def test_the_apply_gc_steps_share_the_phase_progress_report_and_stage(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every apply GC step runs inside one step frame of the post-apply phase."""
    seen: list[object] = []
    monkeypatch.setattr(
        gc_steps.caches,
        "tool_caches",
        lambda: seen.append(gc_console.state()) or 0,
    )
    monkeypatch.setattr(post_apply.shutil, "which", lambda name: "/usr/bin/tool")
    monkeypatch.setattr(post_apply.stream, "run", lambda argv, **o: _result())
    stage_progress = Progress(Identity("post-apply", "post-apply"), interval=60.0)
    report = stream.Report(frozenset({"post-apply"}), tmp_path / "apply.log")
    assert post_apply.run(
        tmp_path,
        ai_sync=False,
        vm_sync=False,
        report=report,
        stage="post-apply",
        progress=stage_progress,
    ).ok
    (active,) = seen
    assert isinstance(active, gc_console.StepState)
    assert active.progress is stage_progress
    assert active.report is report
    assert active.stage == "post-apply"
    assert active.label == "tool caches"
