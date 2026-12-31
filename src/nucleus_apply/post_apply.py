"""The post-apply steps: model, replica, VM, and GC refreshes after a rebuild.

No step raises past its own phase, so one failure never hides the steps after
it. Each failed step records its name, and the run reports the first failure
once at the end. A required step reports its own diagnosis as an error and
records the name without a second line.
"""

import os
import shutil
from dataclasses import dataclass, field
from pathlib import Path

from nucleus.core import stream
from nucleus.core.command import command_argv
from nucleus_apply import console, jellyfin

"""Public API of this module."""
__all__ = ("PostApply", "run")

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
    failed: list[str] = field(default_factory=list)

    def jellyfin(self) -> None:
        """Sync the Jellyfin mirror from every user's declarations."""
        try:
            jellyfin.sync(self.root, report=self.report, stage="post-apply")
        except console.ApplyError as error:
            if not error.reported:
                # WHY re-raised: this arm only owns the failure that already wrote
                # its diagnosis, so anything else must reach the run as it stands.
                raise
            # WHY no line here: the sync reported the cause as an error, so the
            # recorded name is all the run summary still owes the reader.
            self.failed.append("jellyfin-sync")

    def models(self, *, enabled: bool) -> None:
        """Sync the local model catalog, when the operator asked and the tools exist."""
        if not enabled:
            console.say("--no-ai-sync set; skipping post-apply model sync", label="ai")
            return
        if shutil.which("ollama") is None:
            console.say(
                "ollama not found in PATH; skipping post-apply model sync", label="ai"
            )
            return
        console.say("post-apply AI model sync", label="ai")
        if not self._logged(self._command("ai", "sync"), report=self.report):
            console.warn(
                "ai-sync failed: nucleus ai sync exited with an error", label="ai"
            )
            self.failed.append("ai-sync")

    def replica(self, *, enabled: bool) -> None:
        """Create any missing replica trees, which needs ``--replica-sync``."""
        if not enabled:
            console.say(
                "skipping post-apply replica sync (default; pass --replica-sync to "
                "run now)",
                label="replica-sync",
            )
            return
        if shutil.which("rclone") is None:
            console.say(
                "rclone not found in PATH; skipping post-apply replica sync",
                label="replica-sync",
            )
            return
        console.say("post-apply replica sync", label="replica-sync")
        if not self._logged(self._command("cloud", "sync"), report=self.report):
            console.warn(
                "replica-sync failed: nucleus cloud sync exited with an error",
                label="replica-sync",
            )
            self.failed.append("replica-sync")

    def vm(self, *, setup: bool, sync: bool) -> None:
        """Provision the VMs, or refresh their shared config after a successful rebuild."""
        if setup:
            console.say("post-apply VM provisioning (setup)", label="nucleus vm")
            if not self._logged(
                self._command("vm", "setup", "--accept-gsi-license"), report=self.report
            ):
                console.warn(
                    "vm failed: nucleus vm setup exited with an error",
                    label="nucleus vm",
                )
                self.failed.append("vm")
            return
        if not sync:
            console.say(
                "--no-vm-sync set; skipping post-apply VM config refresh",
                label="nucleus vm",
            )
            return
        console.say("post-apply VM config refresh (sync)", label="nucleus vm")
        if not self._logged(self._command("vm", "sync"), report=self.report):
            console.warn(
                "vm failed: nucleus vm sync exited with an error", label="nucleus vm"
            )
            self.failed.append("vm")

    def gc(self) -> None:
        """Collect caches and generations so a rebuild does not leave them to pile up."""
        console.say("post-apply garbage collection", label="gc")
        if not self._logged(self._command("gc"), report=self.report):
            console.warn("gc failed: nucleus gc exited with an error", label="gc")
            self.failed.append("gc")

    def manual(self, manual_host: str) -> None:
        """Print the target host's manual instructions block after a cross-host apply."""
        relative = _MANUAL_PATHS.get(manual_host)
        if relative is None:
            return
        manual = self.root / relative
        if not manual.is_file():
            return
        console.say(
            "steps apply cannot run, everything else is converged", label="manual"
        )
        text = manual.read_text(encoding="utf-8")
        print(text, end="")
        if not text.endswith("\n"):
            print()
        console.say("end of manual steps", label="manual")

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
            stage="post-apply",
        ).ok

    def _environment(self) -> dict[str, str]:
        """Return this process's environment with the live checkout recorded."""
        environment = dict(os.environ)
        environment["NUCLEUS_REPO_ROOT"] = str(self.root)
        return environment


def run(
    root: Path,
    *,
    ai_sync: bool = True,
    replica_sync: bool = False,
    vm_sync: bool = True,
    vm_setup: bool = False,
    manual_host: str = "",
    report: stream.Report | None = None,
    stage: str = "post-apply",
) -> PostApply:
    """Run every post-apply step in its fixed order and record the failures."""
    del stage
    steps = _Steps(root, report)
    steps.jellyfin()
    steps.models(enabled=ai_sync)
    steps.replica(enabled=replica_sync)
    steps.vm(setup=vm_setup, sync=vm_sync)
    steps.gc()
    steps.manual(manual_host)
    return PostApply(ok=not steps.failed, failed=tuple(steps.failed))
