"""Run the best-effort steps a Windows apply performs after it converges.

The system configuration has already been applied by the time this runs, so a
failure warns and the run continues. Two steps decide from a probe rather than
from a flag: the model sync needs ``ollama`` on the path, and the replica sync
needs ``rclone``, so a host that has neither skips them and says so.
"""

import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from nucleus.core import output
from nucleus.core.output import Level

"""Public API of this module."""
__all__ = ("Options", "post_apply")

"""The line that opens the manual setup display."""
_MANUAL_HEADING = "--- MANUAL SETUP (one-time, required) ---"

"""The line that closes the manual setup display."""
_MANUAL_FOOTING = "-------------------------------------------"


@dataclass(frozen=True, slots=True)
class Options:
    """Which of the optional post-apply steps run."""

    replica_sync: bool = False
    """Whether to run the replica sync now rather than leaving it to its task."""

    vm_setup: bool = False
    """Whether to provision the VMs fully instead of refreshing their config."""

    no_ai_sync: bool = False
    """Whether to skip the model sync."""

    no_vm_sync: bool = False
    """Whether to skip the VM config refresh, which only matters without setup."""


def post_apply(
    repo_root: Path,
    *,
    options: Options,
    run: Callable[[str, Path], bool],
    available: Callable[[str], bool],
    gc: Callable[[Path], int],
    manual_path: Path | None = None,
) -> tuple[str, ...]:
    """Run every post-apply step, returning the ones that did not complete.

    ``run`` performs one named step and answers whether it succeeded, raising
    when it could not; ``available`` answers whether a program is on the path;
    and ``gc`` returns the collector's exit status. Injecting the three keeps
    every decision testable, because the steps themselves reach services this
    host does not have.
    """
    incomplete: list[str] = []
    incomplete.extend(_verify_services(repo_root, run))
    incomplete.extend(_sync_models(repo_root, options, run, available))
    incomplete.extend(_sync_replica(repo_root, options, run, available))
    incomplete.extend(_sync_vms(repo_root, options, run))
    incomplete.extend(_collect(repo_root, gc))
    if manual_path is not None and manual_path.is_file():
        _print_manual(manual_path)
    return tuple(incomplete)


def _verify_services(
    repo_root: Path, run: Callable[[str, Path], bool]
) -> tuple[str, ...]:
    """Verify the managed services, which reports rather than aborting."""
    if not _attempt(run, "svc", repo_root):
        _report(
            "svc",
            "some services are inactive (non-fatal; check Event Viewer for details)",
            Level.WARNING,
        )
        return ("svc",)
    return ()


def _sync_models(
    repo_root: Path,
    options: Options,
    run: Callable[[str, Path], bool],
    available: Callable[[str], bool],
) -> tuple[str, ...]:
    """Sync the models, unless the flag or a missing runtime says to skip."""
    if options.no_ai_sync:
        _report("ai", "-NoAISync set; skipping post-apply model sync")
        return ("ai",)
    if not available("ollama"):
        _report("ai", "ollama not found in PATH; skipping post-apply model sync")
        return ("ai",)
    _report("ai", "running post-apply AI model sync...")
    return () if _attempt(run, "ai", repo_root) else ("ai",)


def _sync_replica(
    repo_root: Path,
    options: Options,
    run: Callable[[str, Path], bool],
    available: Callable[[str], bool],
) -> tuple[str, ...]:
    """Sync the cloud replica, unless the flag or a missing runtime says to skip."""
    if not options.replica_sync:
        _report(
            "replica-sync",
            "skipping post-apply replica sync (default; pass -ReplicaSync to run now)",
        )
        return ("replica-sync",)
    if not available("rclone"):
        _report(
            "replica-sync", "rclone not found in PATH; skipping post-apply replica sync"
        )
        return ("replica-sync",)
    _report("replica-sync", "running post-apply replica sync...")
    return () if _attempt(run, "replica-sync", repo_root) else ("replica-sync",)


def _sync_vms(
    repo_root: Path, options: Options, run: Callable[[str, Path], bool]
) -> tuple[str, ...]:
    """Provision the VMs, or refresh their configuration when they already exist."""
    if options.vm_setup:
        _report("vm-setup", "running post-apply VM provisioning (setup)...")
        return () if _attempt(run, "vm-setup", repo_root) else ("vm-setup",)
    if options.no_vm_sync:
        _report("vm-sync", "-NoVMSync set; skipping post-apply VM config refresh")
        return ("vm-sync",)
    _report("vm-sync", "running post-apply VM config refresh...")
    return () if _attempt(run, "vm-sync", repo_root) else ("vm-sync",)


def _collect(repo_root: Path, gc: Callable[[Path], int]) -> tuple[str, ...]:
    """Run the collector and report a non-zero status."""
    _report("gc", "running post-apply garbage collection...")
    status = gc(repo_root)
    if status == 0:
        return ()
    _report(
        "gc",
        f"GC incomplete (system apply succeeded): gc exited with status {status}",
        Level.WARNING,
    )
    return ("gc",)


def _attempt(run: Callable[[str, Path], bool], name: str, repo_root: Path) -> bool:
    """Run one step, reporting a failure as a warning and answering its outcome."""
    try:
        succeeded = run(name, repo_root)
    except (OSError, RuntimeError) as failure:
        _report(
            name,
            f"{name} incomplete (system apply succeeded): {failure}",
            Level.WARNING,
        )
        return False
    if not succeeded:
        _report(name, f"{name} incomplete (system apply succeeded)", Level.WARNING)
    return succeeded


def _print_manual(path: Path) -> None:
    """Write the manual setup section to standard output."""
    print(_MANUAL_HEADING)
    print(path.read_text().rstrip("\n"))
    print(_MANUAL_FOOTING)


def _report(command: str, message: str, level: Level | None = None) -> None:
    """Write one console line for ``message`` at ``level``."""
    output.emit(
        command,
        message,
        level=level,
        palette=output.palette(),
        stdout=sys.stdout,
        stderr=sys.stderr,
    )
