"""The post-apply steps: model, replica, VM, and GC refreshes after a rebuild.

No step raises past its own phase, so one failure never hides the steps after
it. Each failed step records its name, and the run reports the first failure
once at the end. A required step reports its own diagnosis as an error and
records the name without a second line.
"""

import os
import shutil
import sys
from dataclasses import dataclass, field
from pathlib import Path

from nucleus.core import frames, output, stream
from nucleus.core.command import command_argv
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
    """What the steps did: whether any failed, and which ones by step name."""

    ok: bool
    failed: tuple[str, ...]


@dataclass
class _Steps:
    """One post-apply pass: the checkout, the failures so far, and the report."""

    root: Path
    report: stream.Report | None = None
    progress: Progress | None = None
    failed: list[str] = field(default_factory=list)

    def jellyfin(self) -> None:
        """Sync the Jellyfin mirror from every user's declarations."""
        with frames.Step(stages.JELLYFIN, self.progress, suppress=True) as step:
            try:
                jellyfin.sync(
                    self.root,
                    report=self.report,
                    stage=stages.POST_APPLY.id,
                    progress=self.progress,
                )
            except console.ApplyError as error:
                if not error.reported:
                    # WHY re-raised: this arm only owns the failure that already wrote
                    # its diagnosis, so anything else must reach the run as it stands.
                    raise
                # WHY no line here: the sync reported the cause as an error, so the
                # recorded name is all the run summary still owes the reader.
                self.failed.append(f"{stages.JELLYFIN.id}-sync")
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
            if not self._logged(self._command("ai", "sync"), report=self.report):
                console.warn(
                    "ai-sync failed: nucleus ai sync exited with an error",
                    label=stages.AI.name,
                )
                self.failed.append(f"{stages.AI.id}-sync")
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
            if not self._logged(self._command("cloud", "sync"), report=self.report):
                console.warn(
                    "replica-sync failed: nucleus cloud sync exited with an error",
                    label=stages.REPLICA_SYNC.name,
                )
                self.failed.append(stages.REPLICA_SYNC.id)
                step.fail()

    def vm(self, *, setup: bool, sync: bool) -> None:
        """Provision the VMs, or refresh their shared config after a successful rebuild."""
        if setup:
            console.say("post-apply VM provisioning: setup", label=stages.VM.name)
            with frames.Step(stages.VM, self.progress, suppress=True) as step:
                if not self._logged(
                    self._command("vm", "setup", "--accept-gsi-license"),
                    report=self.report,
                ):
                    console.warn(
                        "vm failed: nucleus vm setup exited with an error",
                        label=stages.VM.name,
                    )
                    self.failed.append(stages.VM.id)
                    step.fail()
            return
        if not sync:
            console.say(
                "--no-vm-sync set, skipping post-apply VM config refresh",
                label=stages.VM.name,
            )
            return
        console.say("post-apply VM config refresh: sync", label=stages.VM.name)
        with frames.Step(stages.VM, self.progress, suppress=True) as step:
            if not self._logged(self._command("vm", "sync"), report=self.report):
                console.warn(
                    "vm failed: nucleus vm sync exited with an error",
                    label=stages.VM.name,
                )
                self.failed.append(stages.VM.id)
                step.fail()

    def gc(self) -> None:
        """Collect caches and generations so a rebuild does not leave them to pile up."""
        console.say("post-apply garbage collection", label=stages.GC.name)
        with frames.Step(stages.GC, self.progress, suppress=True) as step:
            if not self._logged(self._command("gc"), report=self.report):
                console.warn(
                    "gc failed: nucleus gc exited with an error", label=stages.GC.name
                )
                self.failed.append(stages.GC.id)
                step.fail()

    def _command(self, command: str, *arguments: str) -> tuple[str, ...]:
        """Return the child argv that runs one nucleus command from this checkout."""
        return command_argv(self.root / "src", command, *arguments)

    def _logged(self, argv: tuple[str, ...], *, report: stream.Report | None) -> bool:
        """Run one step through the shared report and run log under its own label."""
        return stream.run(
            argv,
            display=stream.Display.LIVE,
            label="",
            env=self._environment(),
            merge=True,
            check=False,
            report=report,
            stage=stages.POST_APPLY.id,
            progress=self.progress,
        ).ok

    def _environment(self) -> dict[str, str]:
        """Return this process's environment with the live checkout recorded."""
        environment = dict(os.environ)
        environment["NUCLEUS_REPO_ROOT"] = str(self.root)
        return environment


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
    report: stream.Report | None = None,
    stage: str = stages.POST_APPLY.id,
    progress: Progress | None = None,
) -> PostApply:
    """Run every post-apply step in its fixed order and record the failures."""
    del stage
    steps = _Steps(root, report, progress)
    steps.jellyfin()
    steps.models(enabled=ai_sync)
    steps.replica(enabled=replica_sync)
    steps.vm(setup=vm_setup, sync=vm_sync)
    steps.gc()
    return PostApply(ok=not steps.failed, failed=tuple(steps.failed))
