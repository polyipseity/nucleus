"""The post-apply steps: Jellyfin, model, replica, VM, and GC refreshes.

No step raises past its own phase, so one failure never hides the steps after
it. A step whose child failed prints its own diagnosis inside the step result
and records its identity, and the run reports every failed step once at the
end. A required step reports its own diagnosis as an error and records its
identity without a second line.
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

"""Public API of this module."""
__all__ = ("PostApply", "manual", "run")

"""The host manual path below the checkout root, keyed by host name."""
_MANUAL_PATHS = {
    "MacBook": Path("src/nucleus_macos/host/MANUAL.md"),
    "NixOS": Path("src/nucleus_nixos/host/MANUAL.md"),
    "Windows": Path("src/nucleus_windows/host/MANUAL.md"),
}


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
        """Sync the local model catalog, when the operator asked and the tools exist."""
        if not enabled:
            console.say(
                "--no-ai-sync set, skipping post-apply model sync", label=stages.AI.name
            )
            return
        if shutil.which("ollama") is None:
            console.say(
                "ollama not found in PATH, skipping post-apply model sync",
                label=stages.AI.name,
            )
            return
        console.say("post-apply AI model sync", label=stages.AI.name)
        with frames.Step(stages.AI, self.progress, suppress=True) as step:
            if not self._child(self._command("ai", "sync")):
                self.failed.append(stages.AI)
                step.fail()

    def replica(self, *, enabled: bool) -> None:
        """Create any missing replica trees, which needs ``--replica-sync``."""
        if not enabled:
            console.say(
                "skipping post-apply replica sync, pass --replica-sync to run now",
                label=stages.REPLICA_SYNC.name,
            )
            return
        if shutil.which("rclone") is None:
            console.say(
                "rclone not found in PATH, skipping post-apply replica sync",
                label=stages.REPLICA_SYNC.name,
            )
            return
        console.say("post-apply replica sync", label=stages.REPLICA_SYNC.name)
        with frames.Step(stages.REPLICA_SYNC, self.progress, suppress=True) as step:
            if not self._child(self._command("cloud", "sync")):
                self.failed.append(stages.REPLICA_SYNC)
                step.fail()

    def vm(self, *, setup: bool, sync: bool) -> None:
        """Provision the VMs, or refresh their shared config after a successful rebuild."""
        if setup:
            console.say("post-apply VM provisioning: setup", label=stages.VM.name)
            arguments = ("setup", "--accept-gsi-license")
        elif not sync:
            console.say(
                "--no-vm-sync set, skipping post-apply VM config refresh",
                label=stages.VM.name,
            )
            return
        else:
            console.say("post-apply VM config refresh: sync", label=stages.VM.name)
            arguments = ("sync",)
        with frames.Step(stages.VM, self.progress, suppress=True) as step:
            if not self._child(self._command("vm", *arguments)):
                self.failed.append(stages.VM)
                step.fail()

    def gc(self) -> None:
        """Collect caches and generations so a rebuild does not leave them to pile up."""
        console.say("post-apply garbage collection", label=stages.GC.name)
        with frames.Step(stages.GC, self.progress, suppress=True) as step:
            if not self._child(self._command("gc")):
                self.failed.append(stages.GC)
                step.fail()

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
    """Print the target host's manual instructions block after a cross-host apply."""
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
    paint = output.palette_for(out, sys.stderr)
    output.write_rule(out, stages.MANUAL, "steps apply cannot run", paint=paint)
    output.write_text(out, text)
    if not text.endswith("\n"):
        output.write_text(out, "\n")
    output.write_rule(out, stages.MANUAL, "", paint=paint)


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
    """Run every post-apply step in its fixed order and record the failures."""
    steps = _Steps(root, report, progress, tuple(sudo_prefix), stage)
    steps.jellyfin()
    steps.models(enabled=ai_sync)
    steps.replica(enabled=replica_sync)
    steps.vm(setup=vm_setup, sync=vm_sync)
    steps.gc()
    return PostApply(ok=not steps.failed, failed=tuple(steps.failed))
