"""Tests for the Nix result-symlink scan and the VM build-artifact step."""

from pathlib import Path

import pytest

from nucleus.core import process
from nucleus.core.command import command_argv
from nucleus_gc import artifacts, context, nixgc, steps
from tests.src.nucleus_gc.stub import Recorder, only

"""Public API of this test module (empty)."""
__all__ = ()


@pytest.fixture
def tree(tmp_path: Path) -> Path:
    """Create a checkout-shaped tree with one result symlink of each kind."""
    root = tmp_path / "repo"
    (root / "sub").mkdir(parents=True)
    (root / ".git").mkdir()
    (root / "result").symlink_to("/nix/store/aaaa-one")
    (root / "result-build").symlink_to("/nix/store/bbbb-two")
    (root / "sub" / "result").symlink_to("/nix/store/cccc-three")
    (root / ".git" / "result").symlink_to("/nix/store/dddd-pruned")
    (root / "result-dir").mkdir()
    return root


def test_dry_run_names_each_symlink_and_its_origin(
    tree: Path, removal: Recorder, capsys: pytest.CaptureFixture[str]
) -> None:
    """A dry run explains how each symlink was created and removes nothing."""
    artifacts.nix_build_symlinks(tree, dry_run=True)
    out = capsys.readouterr().out.splitlines()
    assert removal.calls == []
    assert out[0] == (
        f"GC: [dry-run] would remove stale Nix build symlink: {tree / 'result'} -> "
        "/nix/store/aaaa-one"
    )
    assert "Run 'nucleus gc cleanup-nix' or 'rm" in out[1]


def test_pruned_directories_and_real_directories_are_untouched(
    tree: Path, removal: Recorder, capsys: pytest.CaptureFixture[str]
) -> None:
    """``.git`` is pruned and a real ``result-dir`` is reported, not removed."""
    artifacts.nix_build_symlinks(tree, dry_run=False)
    names = {path.relative_to(tree).as_posix() for path in removal.paths}
    assert names == {"result", "result-build", "sub/result"}
    err = capsys.readouterr().err
    assert "left untouched, not a Nix build artifact" in err
    assert "skipping" not in err


def test_real_run_reports_each_removal(
    tree: Path, removal: Recorder, capsys: pytest.CaptureFixture[str]
) -> None:
    """Each removed symlink names the target it pointed at."""
    artifacts.nix_build_symlinks(tree, dry_run=False)
    out = capsys.readouterr().out
    assert (
        f"GC: removed stale Nix build symlink: {tree / 'result'} -> /nix/store/aaaa-one"
        in out
    )


def test_empty_scan_says_so(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """A dry run with nothing to do says so instead of printing nothing."""
    artifacts.nix_build_symlinks(tmp_path, dry_run=True)
    assert capsys.readouterr().out == "GC: no stale Nix build artifacts found.\n"


def test_failed_removal_is_an_error(
    tree: Path, removal: Recorder, capsys: pytest.CaptureFixture[str]
) -> None:
    """A symlink that survives reports an error and a failed count."""
    removal.result = False
    assert artifacts.nix_build_symlinks(tree, dry_run=False) == 3
    captured = capsys.readouterr()
    assert "GC: error: failed to remove stale Nix build symlink" in captured.err
    assert "removed stale Nix build symlink" not in captured.out


def test_failed_symlink_removal_fails_its_step_and_later_steps_run(
    tree: Path,
    removal: Recorder,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A failed symlink removal records its step without aborting later steps."""
    removal.result = False
    monkeypatch.setattr(context, "is_root", lambda: False)
    later: list[str] = []
    monkeypatch.setattr(
        nixgc, "collect_garbage", lambda expiry: later.append(expiry) or 0
    )
    failed = steps.run_steps(tree, only(nix_artifacts_gc=True, nix_gc=True))
    assert [identity.name for identity in failed] == ["Nix artifacts"]
    assert later == ["7d"]
    captured = capsys.readouterr()
    assert (
        "✗ Nix artifacts failed to remove 3 stale Nix build symlinks"
        in captured.out.splitlines()
    )
    assert captured.err.splitlines()[-1] == ("GC: error: failed steps: Nix artifacts")


@pytest.fixture
def vm_home(home: Path) -> Path:
    """Create the VM source tree the step inspects."""
    src = home / "virtual machines" / "src"
    (src / "UTM" / "Packer").mkdir(parents=True)
    (src / "UTM" / ".tmpbuild").mkdir()
    (src / "UTM" / ".x").mkdir()
    return home / "virtual machines"


@pytest.fixture
def vm_repo(tmp_path: Path) -> Path:
    """Create a checkout carrying the VM manifest."""
    root = tmp_path / "manifest-repo"
    (root / "src" / "nucleus_vm" / "manifests").mkdir(parents=True)
    (root / "src" / "nucleus_vm" / "manifests" / "VMs.json").write_text(
        '{"VMs": [{"name": "one"}]}'
    )
    return root


def test_vm_step_skips_without_the_source_tree(
    home: Path, tmp_path: Path, removal: Recorder
) -> None:
    """A host that never provisioned a VM has nothing to clean."""
    assert artifacts.vm_artifacts(tmp_path, dry_run=False, data=False) == 0
    assert removal.calls == []


def test_vm_step_reports_a_missing_manifest(
    vm_home: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A missing manifest fails the step without deleting anything."""
    assert artifacts.vm_artifacts(tmp_path, dry_run=False, data=False) == 1
    err = capsys.readouterr().err
    assert "VM artifact gc cannot run" in err
    assert "skipping" not in err


def test_vm_step_refuses_an_empty_keep_set(
    vm_home: Path, vm_repo: Path, removal: Recorder, capsys: pytest.CaptureFixture[str]
) -> None:
    """An empty ``VMs`` array deletes nothing."""
    (vm_repo / "src" / "nucleus_vm" / "manifests" / "VMs.json").write_text(
        '{"VMs": []}'
    )
    assert artifacts.vm_artifacts(vm_repo, dry_run=False, data=False) == 0
    assert removal.calls == []
    assert capsys.readouterr().out == ""


def test_vm_step_refuses_a_manifest_without_vms(
    vm_home: Path, vm_repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A manifest with no ``VMs`` array fails the step, never an empty keep-set."""
    (vm_repo / "src" / "nucleus_vm" / "manifests" / "VMs.json").write_text("{}")
    assert artifacts.vm_artifacts(vm_repo, dry_run=False, data=False) == 1
    captured = capsys.readouterr()
    assert "GC: error: " in captured.err
    assert "no 'VMs' array" in captured.err


def test_vm_step_failed_packer_removal_returns_failure(
    vm_home: Path,
    vm_repo: Path,
    removal: Recorder,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A surviving Packer leftover fails the step after the VM child runs."""
    removal.result = False
    monkeypatch.setattr(context, "is_root", lambda: False)
    monkeypatch.setattr(
        artifacts.stream,
        "run",
        lambda argv, **_options: process.Completed(
            argv=tuple(argv), returncode=0, stdout="", stderr=""
        ),
    )
    assert artifacts.vm_artifacts(vm_repo, dry_run=False, data=False) == 1
    assert "GC: error: failed to remove temporary VM Packer directory" in (
        capsys.readouterr().err
    )


def test_vm_step_removes_leftovers_and_delegates(
    vm_home: Path,
    vm_repo: Path,
    removal: Recorder,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Packer leftovers go first, then the VM command owns the rest unlabelled."""
    recorded: list[tuple[str, ...]] = []
    labels: list[object] = []
    monkeypatch.setattr(
        artifacts.stream,
        "run",
        lambda argv, **options: (
            recorded.append(tuple(argv))
            or labels.append(options["label"])
            or process.Completed(argv=tuple(argv), returncode=0, stdout="", stderr="")
        ),
    )
    assert artifacts.vm_artifacts(vm_repo, dry_run=False, data=True) == 0
    names = {path.name for path in removal.paths}
    assert names == {"Packer", ".tmpbuild"}
    assert recorded == [command_argv(vm_repo / "src", "vm", "gc", "--gc-data")]
    assert labels == [""]
    out = capsys.readouterr()
    assert "removed temporary VM Packer directory 'UTM/Packer'" in out.out
    assert "removing stale Packer temporary build directory: UTM/.tmpbuild" in out.err


def test_vm_step_dry_run_passes_the_flag(
    vm_home: Path, vm_repo: Path, removal: Recorder, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A dry run removes nothing and forwards ``--dry-run``."""
    recorded: list[tuple[str, ...]] = []
    monkeypatch.setattr(
        artifacts.stream,
        "run",
        lambda argv, **_options: (
            recorded.append(tuple(argv))
            or process.Completed(argv=tuple(argv), returncode=0, stdout="", stderr="")
        ),
    )
    assert artifacts.vm_artifacts(vm_repo, dry_run=True, data=False) == 0
    assert removal.calls == []
    assert recorded == [command_argv(vm_repo / "src", "vm", "gc", "--dry-run")]


def test_vm_step_runs_the_local_removals_and_vm_gc(
    vm_home: Path,
    vm_repo: Path,
    removal: Recorder,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The local removals and VM GC run with no script tree in the checkout."""
    recorded: list[tuple[str, ...]] = []
    monkeypatch.setattr(
        artifacts.stream,
        "run",
        lambda argv, **_options: (
            recorded.append(tuple(argv))
            or process.Completed(argv=tuple(argv), returncode=0, stdout="", stderr="")
        ),
    )
    assert artifacts.vm_artifacts(vm_repo, dry_run=False, data=False) == 0
    names = {path.name for path in removal.paths}
    assert names == {"Packer", ".tmpbuild"}
    assert recorded == [command_argv(vm_repo / "src", "vm", "gc")]
