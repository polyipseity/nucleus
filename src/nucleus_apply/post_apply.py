"""The post-apply steps: Jellyfin, model, replica, and VM refreshes, then the GC steps.

No step raises past its own phase, so one failure never hides the steps after
it. Every step enters its own frame and closes with one elapsed result line,
whether it ran an action or the flags left it with none to take. The
user-scope maintenance steps of :data:`nucleus_gc.steps.APPLY_GC_STEPS` are
top-level siblings of these refreshes, so each closes its own frame and the
phase closes once. A step whose child failed prints its own diagnosis inside
the step result and records its identity, a requested action whose tool is
missing fails the step with what to do about it, and the run reports every
failed step once at the end. A required step reports its own diagnosis as an
error and records its identity without a second line.
"""

import os
import shutil
import sys
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

from nucleus.core import frames, output, stream
from nucleus.core.command import command_argv
from nucleus.core.identity import Identity
from nucleus.core.progress import Progress
from nucleus_apply import console, jellyfin, stages
from nucleus_gc import options as gc_options
from nucleus_gc import steps as gc_steps

"""Public API of this module."""
__all__ = ("MANUAL_MESSAGE", "PostApply", "manual", "run")

"""The host manual path below the checkout root, keyed by host name."""
_MANUAL_PATHS = {
    "MacBook": Path("src/nucleus_macos/host/MANUAL.md"),
    "NixOS": Path("src/nucleus_nixos/host/MANUAL.md"),
    "Windows": Path("src/nucleus_windows/host/MANUAL.md"),
}

"""The phase status line the manual portion opens with."""
MANUAL_MESSAGE = "reading the host manual"

"""What to do when a requested model sync finds no ``ollama`` on the path."""
_MISSING_OLLAMA = "ollama not found in PATH, install ollama or pass --no-ai-sync"

"""What to do when a requested replica sync finds no ``rclone`` on the path."""
_MISSING_RCLONE = (
    "rclone not found in PATH, install rclone or run without --replica-sync"
)


@dataclass(frozen=True)
class PostApply:
    """What the steps did: whether any failed, and which ones by step identity."""

    ok: bool
    failed: tuple[Identity, ...]


def _run_child(
    root: Path,
    argv: tuple[str, ...],
    *,
    report: stream.Report | None,
    stage: str,
    progress: Progress | None,
) -> bool:
    """Run one step through the shared report and run log under its own label."""
    environment = dict(os.environ)
    environment["NUCLEUS_REPO_ROOT"] = str(root)
    return stream.run(
        argv,
        display=stream.Display.LIVE,
        label="",
        env=environment,
        merge=True,
        check=False,
        report=report,
        stage=stage,
        progress=progress,
    ).ok


@dataclass
class _Steps:
    """One post-apply pass: the checkout, the failures so far, and the report."""

    root: Path
    report: stream.Report | None = None
    progress: Progress | None = None
    sudo_prefix: tuple[str, ...] = ()
    stage: str = stages.POST_APPLY.id
    failed: list[Identity] = field(default_factory=list)

    def jellyfin(self) -> None:
        """Sync the Jellyfin mirror from every user's declarations."""
        stage = self.stage
        with frames.Step(stages.JELLYFIN, self.progress, suppress=True) as step:
            try:
                jellyfin.sync(
                    self.root,
                    sudo_prefix=self.sudo_prefix,
                    report=self.report,
                    stage=stage,
                    progress=self.progress,
                )
            except console.ApplyError as error:
                if not error.reported:
                    # WHY re-raised: this arm only owns the failure that already wrote
                    # its diagnosis, so anything else must reach the run as it stands.
                    raise
                self.failed.append(stages.JELLYFIN)
                step.fail()

    def models(self, *, enabled: bool) -> None:
        """Sync the local model catalog, when the operator asked for it."""
        with frames.Step(stages.AI, self.progress, suppress=True) as step:
            if not enabled:
                return
            if shutil.which("ollama") is None:
                self.failed.append(stages.AI)
                step.fail(_MISSING_OLLAMA)
            console.say("post-apply AI model sync", label=stages.AI.name)
            if not self._child(self._command("ai", "sync")):
                self.failed.append(stages.AI)
                step.fail()

    def replica(self, *, enabled: bool) -> None:
        """Create any missing replica trees, when ``--replica-sync`` asked for it."""
        with frames.Step(stages.REPLICA_SYNC, self.progress, suppress=True) as step:
            if not enabled:
                return
            if shutil.which("rclone") is None:
                self.failed.append(stages.REPLICA_SYNC)
                step.fail(_MISSING_RCLONE)
            console.say("post-apply replica sync", label=stages.REPLICA_SYNC.name)
            if not self._child(self._command("cloud", "sync")):
                self.failed.append(stages.REPLICA_SYNC)
                step.fail()

    def vm(self, *, setup: bool, sync: bool) -> None:
        """Provision the VMs, or refresh their shared config after a successful rebuild."""
        with frames.Step(stages.VM, self.progress, suppress=True) as step:
            if setup:
                console.say("post-apply VM provisioning: setup", label=stages.VM.name)
                arguments = ("setup", "--accept-gsi-license")
            elif not sync:
                return
            else:
                console.say("post-apply VM config refresh: sync", label=stages.VM.name)
                arguments = ("sync",)
            try:
                ok = self._child(self._command("vm", *arguments))
            except OSError as error:
                # WHY caught: a VM child the runner cannot spawn raises instead of
                # returning a status, and this step owns it so the GC steps run.
                self.failed.append(stages.VM)
                step.fail(f"cannot start the VM child: {error}")
            if not ok:
                self.failed.append(stages.VM)
                step.fail()

    def gc(self) -> None:
        """Collect caches and generations as top-level steps of this phase."""
        self.failed.extend(
            gc_steps.run_steps(
                self.root,
                gc_options.parse(()),
                apply_steps=gc_steps.APPLY_GC_STEPS,
                sudo_prefix=self.sudo_prefix,
                progress=self.progress,
                report=self.report,
                stage=self.stage,
                announce=False,
            )
        )

    def _command(self, command: str, *arguments: str) -> tuple[str, ...]:
        """Return the child argv that runs one nucleus command from this checkout."""
        return command_argv(self.root / "src", command, *arguments)

    def _child(self, argv: tuple[str, ...]) -> bool:
        """Run one step's child and report whether it succeeded."""
        stage = self.stage
        return _run_child(
            self.root,
            argv,
            report=self.report,
            stage=stage,
            progress=self.progress,
        )


def manual(root: Path, manual_host: str) -> None:
    """Print the target host's manual body inside its caller's manual step."""
    relative = _MANUAL_PATHS.get(manual_host)
    if relative is None:
        return
    manual_file = root / relative
    if not manual_file.is_file():
        return
    text = manual_file.read_text(encoding="utf-8")
    if not text:
        return
    out = sys.stdout
    output.write_text(out, text)
    if not text.endswith("\n"):
        output.write_text(out, "\n")


def run(
    root: Path,
    *,
    ai_sync: bool = True,
    replica_sync: bool = False,
    vm_sync: bool = True,
    vm_setup: bool = False,
    sudo_prefix: Sequence[str] = (),
    report: stream.Report | None = None,
    stage: str = stages.POST_APPLY.id,
    progress: Progress | None = None,
) -> PostApply:
    """Run every post-apply step in its fixed order and record the failures.

    Every step closes with its own result line, so a step the flags leave with no
    work prints its tick instead of a note about being left out.
    """
    steps = _Steps(root, report, progress, tuple(sudo_prefix), stage)
    steps.jellyfin()
    steps.models(enabled=ai_sync)
    steps.replica(enabled=replica_sync)
    steps.vm(setup=vm_setup, sync=vm_sync)
    steps.gc()
    return PostApply(ok=not steps.failed, failed=tuple(steps.failed))
