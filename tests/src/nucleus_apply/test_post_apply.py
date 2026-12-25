"""Tests for the post-apply steps: order, best-effort failures, and the log."""

from pathlib import Path

import pytest

from nucleus.core import process, stream
from nucleus.core.command import command_argv
from nucleus_apply import console, post_apply

"""Public API of this test module (empty)."""
__all__ = ()


def _result(status: int = 0) -> process.Completed:
    """Return a completed result with the given exit status."""
    return process.Completed(argv=(), returncode=status, stdout="", stderr="")


@pytest.fixture(name="log_root", autouse=True)
def fixture_log_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Point the app-wide log root at the temporary tree."""
    logs = tmp_path / "logs"
    monkeypatch.setattr(post_apply.env, "log_dir", lambda root: logs)
    return logs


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
    assert "replica-sync: skipping post-apply replica sync" in out


def test_a_failed_step_warns_and_names_its_phase(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A failing refresh records its phase name and never raises."""
    monkeypatch.setattr(post_apply.shutil, "which", lambda name: "/usr/bin/tool")
    monkeypatch.setattr(post_apply.stream, "run", lambda argv, **o: _result(1))
    outcome = post_apply.run(tmp_path)
    assert outcome.ok is False
    assert outcome.failed == ("ai-sync", "vm", "gc")
    err = capsys.readouterr().err
    assert "ai: warning: nucleus ai sync exited with an error" in err
    assert "nucleus vm: warning: nucleus vm sync exited with an error" in err
    assert "gc: warning: nucleus gc exited with an error" in err


def test_steps_run_in_order(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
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


def test_vm_setup_replaces_the_sync_step(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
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


def test_disabled_syncs_report_their_flags(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The disabling flags print their skip lines."""
    _script(tmp_path, "vm.sh")
    post_apply.run(tmp_path, ai_sync=False, vm_sync=False)
    out = capsys.readouterr().out
    assert "ai: --no-ai-sync set; skipping post-apply model sync" in out
    assert "nucleus vm: --no-vm-sync set; skipping post-apply VM config refresh" in out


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


def test_a_failed_jellyfin_sync_warns_and_names_its_phase(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A Jellyfin convergence the server refused is reported and never raised."""

    def fail(_root: Path) -> None:
        """Refuse the convergence the way a missing administrator does."""
        raise console.ApplyError("no admin Jellyfin account configured")

    monkeypatch.setattr(post_apply.jellyfin, "sync", fail)
    monkeypatch.setattr(post_apply.shutil, "which", lambda name: "/usr/bin/tool")
    monkeypatch.setattr(post_apply.stream, "run", lambda argv, **o: _result())
    outcome = post_apply.run(tmp_path, ai_sync=False, vm_sync=False)
    assert outcome.ok is False
    assert outcome.failed == ("jellyfin-sync",)
    assert "jellyfin-sync: warning: Jellyfin sync failed: no admin" in (
        capsys.readouterr().err
    )


def test_the_jellyfin_sync_runs_first(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The Jellyfin step converges before any refresh that depends on it."""
    order: list[str] = []
    monkeypatch.setattr(
        post_apply.jellyfin,
        "sync",
        lambda root: order.append(f"jellyfin:{root.name}"),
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


def test_the_manual_block_prints_for_the_named_host(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The cross-host apply ends with the target host's manual instructions."""
    manual = tmp_path / "src" / "nucleus_windows" / "host" / "MANUAL.md"
    manual.parent.mkdir(parents=True)
    manual.write_text("manual body\n", encoding="utf-8")
    post_apply.run(tmp_path, ai_sync=False, vm_sync=False, manual_host="Windows")
    assert capsys.readouterr().out.endswith("\nmanual body\n\n")


def test_one_log_file_serves_every_step(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The log name is resolved once, so later steps append to the same file."""
    logs: list[Path] = []

    def fake_run(argv: tuple[str, ...], **options: object) -> process.Completed:
        """Record the log file each step appended to."""
        log = options["log"]
        assert isinstance(log, Path)
        assert options["merge"] is True
        assert options["display"] is stream.Display.LIVE
        assert options["label"] == "post-apply"
        logs.append(log)
        return _result()

    for name in ("ai.sh", "gc.sh"):
        _script(tmp_path, name)
    monkeypatch.setattr(post_apply.shutil, "which", lambda name: "/usr/bin/tool")
    monkeypatch.setattr(post_apply.stream, "run", fake_run)
    monkeypatch.setenv("NUCLEUS_USER_ROOT", str(tmp_path / "root"))
    post_apply.run(tmp_path)
    assert len(logs) == 3
    assert logs[0] == logs[1] == logs[2]
    assert logs[0].name.startswith("apply-")
