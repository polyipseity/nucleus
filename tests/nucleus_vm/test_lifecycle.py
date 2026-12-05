"""Tests for ``start``, ``stop``, and ``resize``, always through stubs."""

import json
import sys

import pytest

from nucleus import Invocation
from nucleus_vm import cli, sizes

from .conftest import Tree, child

"""Public API of this test module (empty)."""
__all__ = ()


def _run(*arguments: str) -> int:
    """Run the command with ``arguments`` and return its status."""
    return cli.main(Invocation("vm", arguments, frozenset(), {}))


def _repo(tree: Tree) -> tuple[str, ...]:
    """Return the leading arguments that name ``tree``'s checkout."""
    return ("--repo-root", tree.repo.as_posix())


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("8GB", 8_000_000_000),
        ("8 GB", 8_000_000_000),
        ("1kB", 1_000),
        ("1kiB", 1_024),
        ("2MiB", 2_097_152),
        ("1TB", 1_000_000_000_000),
        ("1TiB", 1_099_511_627_776),
    ],
)
def test_size_grammar_accepts_every_suffix(
    text: str, expected: int, capsys: pytest.CaptureFixture[str]
) -> None:
    """Each documented spelling parses to its exact byte count."""
    assert sizes.parse_size(text) == expected
    assert capsys.readouterr().err == ""


@pytest.mark.parametrize("text", ["8KB", "8", "8gb", "8  GB", "GB", "-1GB", "1KiB"])
def test_size_grammar_rejects_every_malformed_spelling(
    text: str, capsys: pytest.CaptureFixture[str]
) -> None:
    """A malformed size abandons the run with the shell's message."""
    with pytest.raises(Exception, match="invalid size string"):
        sizes.parse_size(text)
    assert f"invalid size string '{text}'" in capsys.readouterr().err


def test_start_runs_the_generated_script_and_keeps_its_exit_status(tree: Tree) -> None:
    """The script replaces this process, so its status is the command's status."""
    marker = tree.root / "started"
    script = tree.vm_dir / "scripts" / "start-NixOS.sh"
    script.write_text(f"#!/bin/sh\ntouch '{marker}'\nexit 7\n", encoding="utf-8")
    script.chmod(0o755)
    completed = child(tree).run(*_repo(tree), "start", "NixOS")
    assert completed.returncode == 7
    assert marker.is_file()
    assert completed.stdout == "vm: starting VM 'NixOS' via generated script...\n"
    assert "done" not in completed.stdout


def test_stop_runs_the_generated_script(tree: Tree) -> None:
    """The generated stop script owns the exit status, as ``exec`` did."""
    marker = tree.root / "stopped"
    script = tree.vm_dir / "scripts" / "stop-NixOS.sh"
    script.write_text(f"#!/bin/sh\ntouch '{marker}'\n", encoding="utf-8")
    script.chmod(0o755)
    completed = child(tree).run(*_repo(tree), "stop", "NixOS")
    assert completed.returncode == 0
    assert marker.is_file()
    assert completed.stdout == "vm: stopping VM 'NixOS' via generated script...\n"


def test_start_without_a_script_falls_back_to_the_host_hypervisor(tree: Tree) -> None:
    """Setup not having run leaves the direct hypervisor call as the fallback."""
    completed = child(tree).run(*_repo(tree), "start", "NixOS")
    expected = "utmctl" if sys.platform == "darwin" else "virsh"
    assert completed.returncode == 0
    assert (expected, "start NixOS") in tree.calls()


def test_start_refuses_an_unknown_vm(
    tree: Tree, capsys: pytest.CaptureFixture[str]
) -> None:
    """A VM absent from the manifest is named before any tool runs."""
    assert _run(*_repo(tree), "start", "Ghost") == 1
    assert capsys.readouterr().err == "vm: error: VM 'Ghost' not found in manifest\n"


def test_start_without_a_name_repeats_the_usage(
    tree: Tree, capsys: pytest.CaptureFixture[str]
) -> None:
    """A missing name is a caller mistake and prints the contract."""
    assert _run(*_repo(tree), "start") == 1
    captured = capsys.readouterr()
    assert captured.err.startswith("vm: error: start requires a VM name\n")


def test_resize_grows_the_checked_disk(
    tree: Tree, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A grow passes the byte count to qemu-img and reports both sizes."""
    disk = tree.vm_dir / "data" / "NixOS.qcow2"
    disk.write_bytes(b"qcow2")
    monkeypatch.setenv("QEMU_SIZE", "1000")
    assert _run(*_repo(tree), "resize", "NixOS", "2kB") == 0
    assert ("qemu-img", f"resize {disk} 2000") in tree.calls()
    out = capsys.readouterr().out.splitlines()
    assert out == [
        "vm: resized 'NixOS' disk: 1000 -> 2000 bytes",
        "vm: done",
    ]


def test_resize_refuses_a_shrink_without_the_flag(
    tree: Tree, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A shrink can destroy data, so it stays opt-in."""
    disk = tree.vm_dir / "data" / "NixOS.qcow2"
    disk.write_bytes(b"qcow2")
    monkeypatch.setenv("QEMU_SIZE", "2000")
    assert _run(*_repo(tree), "resize", "NixOS", "1kB") == 1
    assert "shrink requires --allow-shrink" in capsys.readouterr().err
    assert ("qemu-img", f"resize {disk} 1000") not in tree.calls()


def test_resize_with_allow_shrink_passes_the_flag(
    tree: Tree, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The opt-in reaches qemu-img as ``--shrink``."""
    disk = tree.vm_dir / "data" / "NixOS.qcow2"
    disk.write_bytes(b"qcow2")
    monkeypatch.setenv("QEMU_SIZE", "2000")
    assert _run(*_repo(tree), "resize", "NixOS", "1kB", "--allow-shrink") == 0
    assert ("qemu-img", f"resize --shrink {disk} 1000") in tree.calls()


def test_resize_refuses_a_running_vm(
    tree: Tree, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Resizing a running guest corrupts it, so it is refused."""
    (tree.vm_dir / "data" / "NixOS.qcow2").write_bytes(b"qcow2")
    monkeypatch.setenv("QEMU_SIZE", "1000")
    monkeypatch.setenv("TART_JSON", json.dumps([{"Name": "NixOS", "Running": True}]))
    assert _run(*_repo(tree), "resize", "NixOS", "2kB") == 1
    assert "is running; stop it before resizing" in capsys.readouterr().err


def test_resize_requires_two_arguments(
    tree: Tree, capsys: pytest.CaptureFixture[str]
) -> None:
    """The size is mandatory and the message names the shape."""
    assert _run(*_repo(tree), "resize", "NixOS") == 1
    assert "resize requires a VM name and a size" in capsys.readouterr().err


def test_resize_refuses_a_missing_disk(
    tree: Tree, capsys: pytest.CaptureFixture[str]
) -> None:
    """No writable disk means setup has not run for this VM."""
    assert _run(*_repo(tree), "resize", "NixOS", "2kB") == 1
    assert "writable disk not found for 'NixOS'" in capsys.readouterr().err
