"""Tests for the post-apply steps: order, best-effort failures, and the log."""

import sys
from pathlib import Path

import pytest

from nucleus.core import process, stream
from nucleus.core.command import command_argv
from nucleus.core.identity import Identity
from nucleus.core.progress import Progress
from nucleus_apply import console, post_apply, stages

"""Public API of this test module (empty)."""
__all__ = ()

"""The 80-column rule that opens the manual block."""
_MANUAL_OPEN_RULE = (
    "━━━━━━━━━━━━━━━━━━━━━━━━ manual: steps apply cannot run ━━━━━━━━━━━━━━━━━━━━━━━━"
)

"""The 80-column rule that closes the manual block."""
_MANUAL_CLOSE_RULE = (
    "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━ end of manual ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
)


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
        command_argv(tmp_path / "src", "gc"),
    ]
    out = capsys.readouterr().out
    assert "not found at" not in out
    assert "ai: post-apply AI model sync" in out
    assert "vm: post-apply VM config refresh: sync" in out
    assert "gc: post-apply garbage collection" in out
    assert "replica sync: skipping post-apply replica sync" in out
    assert "running" not in out


def test_a_failed_step_prints_one_cross_and_no_warning(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A failing refresh records its own step identity once and never raises."""
    monkeypatch.setattr(post_apply.shutil, "which", lambda name: "/usr/bin/tool")
    monkeypatch.setattr(post_apply.stream, "run", lambda argv, **o: _result(1))
    outcome = post_apply.run(tmp_path)
    assert outcome.ok is False
    assert outcome.failed == (stages.AI, stages.VM, stages.GC)
    captured = capsys.readouterr()
    assert captured.err == ""
    assert "✗ ai failed after " in captured.out
    assert "✗ vm failed after " in captured.out
    assert "✗ gc failed after " in captured.out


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
    assert [step.name for step in outcome.failed] == ["vm"]
    assert "vm failed: nucleus vm sync" not in capsys.readouterr().err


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
    for name in ("jellyfin", "ai", "replica sync", "vm", "gc"):
        assert captured.out.count(f"✓ {name} done in ") == 1
        assert f"✗ {name} failed after " not in captured.out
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
        command_argv(tmp_path / "src", "gc"),
    ]
    out = capsys.readouterr().out
    assert "ai: post-apply AI model sync" in out
    assert "replica sync: post-apply replica sync" in out
    assert "vm: post-apply VM config refresh: sync" in out
    assert "gc: post-apply garbage collection" in out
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
        command_argv(tmp_path / "src", "gc"),
    ]
    out = capsys.readouterr().out
    assert "vm: post-apply VM provisioning: setup" in out
    assert "running" not in out


def test_disabled_syncs_report_their_flags(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The disabling flags print their skip lines."""
    _script(tmp_path, "vm.sh")
    post_apply.run(tmp_path, ai_sync=False, vm_sync=False)
    out = capsys.readouterr().out
    assert "ai: --no-ai-sync set, skipping post-apply model sync" in out
    assert "vm: --no-vm-sync set, skipping post-apply VM config refresh" in out


def test_missing_tools_skip_the_sync(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A missing ``ollama`` or ``rclone`` skips that sync without spawning it."""
    monkeypatch.setattr(post_apply.shutil, "which", lambda name: None)
    recorded: list[tuple[str, ...]] = []
    monkeypatch.setattr(
        post_apply.stream, "run", lambda argv, **o: recorded.append(argv) or _result()
    )
    outcome = post_apply.run(tmp_path, replica_sync=True)
    assert outcome.ok is True
    out = capsys.readouterr().out
    assert "ollama not found in PATH" in out
    assert "rclone not found in PATH" in out
    assert recorded == [
        command_argv(tmp_path / "src", "vm", "sync"),
        command_argv(tmp_path / "src", "gc"),
    ]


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
        stages.GC,
    )
    assert [step.name for step in outcome.failed] == [
        "jellyfin",
        "ai",
        "replica sync",
        "vm",
        "gc",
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
    post_apply.run(tmp_path, ai_sync=False, vm_sync=False)
    assert order[:1] == [f"jellyfin:{tmp_path.name}"]
    assert len(order) == 2


@pytest.mark.parametrize("body", ["manual body\n", "manual body"])
def test_the_manual_is_framed_by_two_full_width_rules(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    body: str,
) -> None:
    """The dispatched manual is framed by two full-width rules."""
    manual = tmp_path / "src" / "nucleus_macos" / "host" / "MANUAL.md"
    manual.parent.mkdir(parents=True)
    manual.write_text(body, encoding="utf-8")
    post_apply.manual(tmp_path, "MacBook")
    out = capsys.readouterr().out
    assert out == (f"{_MANUAL_OPEN_RULE}\nmanual body\n{_MANUAL_CLOSE_RULE}\n")


def test_an_empty_manual_prints_no_rules(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """An empty manual prints neither rule nor body."""
    manual = tmp_path / "src" / "nucleus_macos" / "host" / "MANUAL.md"
    manual.parent.mkdir(parents=True)
    manual.write_text("", encoding="utf-8")
    post_apply.manual(tmp_path, "MacBook")
    out = capsys.readouterr().out
    assert _MANUAL_OPEN_RULE not in out
    assert _MANUAL_CLOSE_RULE not in out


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
    assert "✓ jellyfin done in " in out
    assert "✓ gc done in " in out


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
    assert "✗ ai failed after " in out
    assert "✗ gc failed after " in out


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

    for name in ("ai.sh", "gc.sh"):
        _script(tmp_path, name)
    monkeypatch.setattr(post_apply.shutil, "which", lambda name: "/usr/bin/tool")
    monkeypatch.setattr(post_apply.stream, "run", fake_run)
    post_apply.run(tmp_path, report=report)
    assert len(seen) == 3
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
