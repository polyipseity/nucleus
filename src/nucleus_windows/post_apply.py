"""Run the post-apply steps a Windows apply performs after it converges.

The system configuration has already been applied by the time this runs, so a
failure never aborts the sequence: the step reports its own cause once and the
entry point fails at the end. The service verification is the exception, as it
is on POSIX: it only warns, so it is neither named nor status-changing. A step
the flags leave with no work to do prints nothing and records no failure, and a
step the operator asked for whose program is missing fails naming what to do
about it.
"""

import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from nucleus.core import output
from nucleus.core.identity import Identity
from nucleus.core.output import Level
from nucleus_apply import stages

"""Public API of this module."""
__all__ = ("Options", "post_apply")


@dataclass(frozen=True, slots=True)
class Options:
    """Which of the optional post-apply steps run."""

    replica_sync: bool = False
    """Whether to run the replica sync now rather than leaving it to its task."""

    vm_setup: bool = False
    """Whether to provision the VMs fully instead of refreshing their config."""

    no_ai_sync: bool = False
    """Whether the run leaves the model sync to its scheduled task."""

    no_vm_sync: bool = False
    """Whether the run leaves the VM config refresh alone without setup."""


"""The canonical identity each named post-apply step reports under."""
_IDENTITIES = {
    "ai": stages.AI,
    "gc": stages.GC,
    "replica-sync": stages.REPLICA_SYNC,
    "svc": stages.SVC,
    "vm-setup": stages.VM,
    "vm-sync": stages.VM,
}

"""What to do when a requested model sync finds no ``ollama`` on the path."""
_MISSING_OLLAMA = "ollama not found in PATH, install ollama or pass --no-ai-sync"

"""What to do when a requested replica sync finds no ``rclone`` on the path."""
_MISSING_RCLONE = (
    "rclone not found in PATH, install rclone or run without --replica-sync"
)


def post_apply(
    repo_root: Path,
    *,
    options: Options,
    run: Callable[[str, Path], bool],
    available: Callable[[str], bool],
    gc: Callable[[Path], int],
) -> tuple[str, ...]:
    """Run every post-apply step, returning the names of the ones that failed.

    ``run`` performs one named step and answers whether it succeeded, raising
    when it could not; ``available`` answers whether a program is on the path;
    and ``gc`` returns the collector's exit status. Injecting the three keeps
    every decision testable, because the steps themselves reach services this
    host does not have. A step whose flag left it no work is not a failure, and
    one the operator asked for whose program is missing is, so the steps that
    did not complete are named here. The service verification is the warn-only
    exception, as it is neither named nor status-changing.
    """
    failed: list[str] = []
    failed.extend(_verify_services(repo_root, run))
    failed.extend(_sync_models(repo_root, options, run, available))
    failed.extend(_sync_replica(repo_root, options, run, available))
    failed.extend(_sync_vms(repo_root, options, run))
    failed.extend(_collect(repo_root, gc))
    return tuple(failed)


def _verify_services(
    repo_root: Path, run: Callable[[str, Path], bool]
) -> tuple[str, ...]:
    """Verify the managed services, warning without failing the run when any is reported."""
    # WHY nothing is recorded: ``nucleus svc verify`` answers 1 for every instance
    # it reports, whether inactive, configured but not loaded, unqueryable, or in
    # error, and that warn-only answer leaves the apply standing on POSIX, so this
    # step reports and never fails the entry point.
    _attempt(
        run,
        "svc",
        repo_root,
        reason=(
            "nucleus svc verify did not report all services active, rerun "
            "'nucleus svc verify' or check the run log"
        ),
    )
    return ()


def _sync_models(
    repo_root: Path,
    options: Options,
    run: Callable[[str, Path], bool],
    available: Callable[[str], bool],
) -> tuple[str, ...]:
    """Sync the models, unless the flag leaves them to their scheduled task."""
    if options.no_ai_sync:
        return ()
    if not available("ollama"):
        _report("ai", _MISSING_OLLAMA, Level.WARNING)
        return ("ai",)
    _report("ai", "post-apply AI model sync")
    return (
        ()
        if _attempt(run, "ai", repo_root, reason="nucleus ai sync exited with an error")
        else ("ai",)
    )


def _sync_replica(
    repo_root: Path,
    options: Options,
    run: Callable[[str, Path], bool],
    available: Callable[[str], bool],
) -> tuple[str, ...]:
    """Sync the cloud replica, when the operator asked for it now."""
    if not options.replica_sync:
        return ()
    if not available("rclone"):
        _report("replica-sync", _MISSING_RCLONE, Level.WARNING)
        return ("replica-sync",)
    _report("replica-sync", "post-apply replica sync")
    return (
        ()
        if _attempt(
            run,
            "replica-sync",
            repo_root,
            reason="nucleus cloud sync exited with an error",
        )
        else ("replica-sync",)
    )


def _sync_vms(
    repo_root: Path, options: Options, run: Callable[[str, Path], bool]
) -> tuple[str, ...]:
    """Provision the VMs, or refresh their configuration when they already exist."""
    if options.vm_setup:
        _report("vm-setup", "post-apply VM provisioning: setup")
        return (
            ()
            if _attempt(
                run,
                "vm-setup",
                repo_root,
                reason="nucleus vm setup exited with an error",
            )
            else ("vm-setup",)
        )
    if options.no_vm_sync:
        return ()
    _report("vm-sync", "post-apply VM config refresh")
    return (
        ()
        if _attempt(
            run, "vm-sync", repo_root, reason="nucleus vm sync exited with an error"
        )
        else ("vm-sync",)
    )


def _collect(repo_root: Path, gc: Callable[[Path], int]) -> tuple[str, ...]:
    """Run the collector and name a non-zero status."""
    _report("gc", "post-apply garbage collection")
    status = gc(repo_root)
    if status == 0:
        return ()
    _report(
        "gc",
        f"{_identity('gc').name} failed: nucleus gc exited with status {status}",
        Level.WARNING,
    )
    return ("gc",)


def _attempt(
    run: Callable[[str, Path], bool],
    name: str,
    repo_root: Path,
    *,
    reason: str,
) -> bool:
    """Run one step and report a failure once as a warning naming the cause.

    The cause is the exception text when the step raised and ``reason`` when it
    answered a failure, so the reader sees one line per failed step and never a
    claim that the apply succeeded.
    """
    try:
        succeeded = run(name, repo_root)
    except (OSError, RuntimeError) as failure:
        _report(name, f"{_identity(name).name} failed: {failure}", Level.WARNING)
        return False
    if not succeeded:
        _report(name, f"{_identity(name).name} failed: {reason}", Level.WARNING)
    return succeeded


def _identity(step: str) -> Identity:
    """Return the canonical identity the named step reports under."""
    return _IDENTITIES[step]


def _report(step: str, message: str, level: Level | None = None) -> None:
    """Write one console line for ``message`` under the step's canonical identity."""
    output.emit(
        _identity(step).name,
        message,
        level=level,
        palette=output.palette(),
        stdout=sys.stdout,
        stderr=sys.stderr,
    )
