"""Tests for the post-apply steps: order, best-effort failures, and the log."""

from pathlib import Path

import pytest

from nucleus.core import process
from nucleus_apply import post_apply

"""Public API of this test module (empty)."""
__all__ = ()


@pytest.fixture(name="log_root", autouse=True)
def fixture_log_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Point the app-wide log root at the temporary tree."""
    logs = tmp_path / "logs"
    monkeypatch.setattr(post_apply.env, "log_dir", lambda root: logs)
    return logs


def _completed(status: int = 0) -> process.Completed:
    """Return a captured result with the given status."""
    return process.Completed(argv=(), returncode=status, stdout="", stderr="")


def _script(root: Path, name: str) -> Path:
    """Create an executable step script at ``<root>/scripts/<name>``."""
    script = root / "scripts" / name
    script.parent.mkdir(parents=True, exist_ok=True)
    script.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    script.chmod(0o755)
    return script


def test_missing_scripts_skip_every_step_with_its_label(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """An absent script prints the skip line under that step's label."""
    monkeypatch.setattr(post_apply.shutil, "which", lambda name: "/usr/bin/tool")
    outcome = post_apply.run(tmp_path)
    assert outcome.ok is True
    assert outcome.failed == ()
    err = capsys.readouterr().out
    assert "ai: scripts/ai.sh not found at" in err
    assert "replica-sync: skipping post-apply replica sync" in err
    assert "nucleus-vm: scripts/vm.sh not found at" in err
    assert "gc: scripts/gc.sh not found at" in err


def test_a_failed_step_warns_and_names_its_phase(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A failing refresh records its phase name and never raises."""
    _script(tmp_path, "gc.sh")
    _script(tmp_path, "ai.sh")
    monkeypatch.setattr(post_apply.shutil, "which", lambda name: "/usr/bin/tool")
    monkeypatch.setattr(post_apply.stream, "forward", lambda argv, **o: _completed(0))
    monkeypatch.setattr(post_apply.stream, "tee", lambda argv, **o: 1)
    outcome = post_apply.run(tmp_path)
    assert outcome.ok is False
    assert outcome.failed == ("ai-sync", "gc")
    err = capsys.readouterr().err
    assert "ai: warning: ai.sh sync exited with an error" in err
    assert "gc: warning: gc.sh exited with an error" in err


def test_steps_run_in_the_shell_order(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Each step runs once, in the order the shell ran them."""
    for name in ("ai.sh", "cloud.sh", "vm.sh", "gc.sh"):
        _script(tmp_path, name)
    monkeypatch.setattr(post_apply.shutil, "which", lambda name: "/usr/bin/tool")
    ran: list[str] = []

    def fake_tee(argv: tuple[str, ...], **options: object) -> int:
        """Record which step script ran."""
        ran.append(Path(argv[1]).name)
        return 0

    monkeypatch.setattr(post_apply.stream, "tee", fake_tee)
    outcome = post_apply.run(tmp_path, replica_sync=True)
    assert outcome.ok is True
    assert ran == ["ai.sh", "cloud.sh", "vm.sh", "gc.sh"]


def test_vm_setup_replaces_the_sync_step(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``--vm-setup`` provisions the VMs and skips the config refresh."""
    _script(tmp_path, "vm.sh")
    seen: list[tuple[str, ...]] = []
    monkeypatch.setattr(
        post_apply.stream, "tee", lambda argv, **o: seen.append(argv) or 0
    )
    post_apply.run(tmp_path, vm_setup=True)
    assert seen == [
        ("bash", str(tmp_path / "scripts" / "vm.sh"), "setup", "--accept-gsi-license")
    ]


def test_disabled_syncs_report_their_flags(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The disabling flags print the shell's skip lines."""
    _script(tmp_path, "vm.sh")
    post_apply.run(tmp_path, ai_sync=False, vm_sync=False)
    out = capsys.readouterr().out
    assert "ai: --no-ai-sync set; skipping post-apply model sync" in out
    assert "nucleus-vm: --no-vm-sync set; skipping post-apply VM config refresh" in out


def test_missing_tools_skip_the_sync(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A missing ``ollama`` or ``rclone`` skips that sync without a failure."""
    _script(tmp_path, "ai.sh")
    _script(tmp_path, "cloud.sh")
    monkeypatch.setattr(post_apply.shutil, "which", lambda name: None)
    outcome = post_apply.run(tmp_path, replica_sync=True)
    assert outcome.ok is True
    out = capsys.readouterr().out
    assert "ollama not found in PATH" in out
    assert "rclone not found in PATH" in out


def test_the_manual_block_prints_for_the_named_host(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The cross-host apply ends with the target host's manual instructions."""
    manual = tmp_path / "src" / "hosts" / "Windows" / "MANUAL.md"
    manual.parent.mkdir(parents=True)
    manual.write_text("manual body\n", encoding="utf-8")
    post_apply.run(tmp_path, ai_sync=False, vm_sync=False, manual_host="Windows")
    assert capsys.readouterr().out.endswith("\nmanual body\n\n")


def test_one_log_file_serves_every_step(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The log name is resolved once, so later steps append to the same file."""
    logs: list[Path] = []

    def fake_tee(argv: tuple[str, ...], **options: object) -> int:
        """Record the log file each step appended to."""
        log = options["log"]
        assert isinstance(log, Path)
        logs.append(log)
        return 0

    for name in ("ai.sh", "gc.sh"):
        _script(tmp_path, name)
    monkeypatch.setattr(post_apply.shutil, "which", lambda name: "/usr/bin/tool")
    monkeypatch.setattr(post_apply.stream, "tee", fake_tee)
    monkeypatch.setenv("NUCLEUS_USER_ROOT", str(tmp_path / "root"))
    post_apply.run(tmp_path)
    assert len(logs) == 2
    assert logs[0] == logs[1]
    assert logs[0].name.startswith("apply-")
