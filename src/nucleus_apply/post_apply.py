"""The post-apply steps: model, replica, VM, and GC refreshes after a rebuild.

Each step is best-effort by design. The system apply already succeeded, so one
failed refresh warns and is named in the recorded phase instead of failing the
whole apply, which is what the shell's post-apply step did.
"""

import os
import shutil
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from nucleus_apply import console, env, stream

"""Public API of this module."""
__all__ = ("PostApply", "run")


@dataclass(frozen=True)
class PostApply:
    """What the steps did: whether any failed, and which ones by shell phase name."""

    ok: bool
    failed: tuple[str, ...]


@dataclass
class _Steps:
    """One post-apply pass: the checkout, the failures so far, and the shared log."""

    root: Path
    failed: list[str] = field(default_factory=list)
    log: Path | None = None

    def jellyfin(self) -> None:
        """Sync the Jellyfin mirror when provisioning left a script for it."""
        script = self.root / "src" / "scripts" / "services" / "jellyfin-sync.sh"
        if not script.is_file():
            return
        completed = stream.forward(("bash", str(script)), env=self._environment())
        if not completed.ok:
            console.warn(
                "jellyfin-sync.sh exited with an error (system apply succeeded)",
                label="jellyfin-sync",
            )
            self.failed.append("jellyfin-sync")

    def models(self, *, enabled: bool) -> None:
        """Sync the local model catalog, when the operator asked and the tools exist."""
        if not enabled:
            console.say("--no-ai-sync set; skipping post-apply model sync", label="ai")
            return
        script = self.root / "scripts" / "ai.sh"
        if not script.is_file():
            console.say(
                f"scripts/ai.sh not found at {script}; skipping model sync", label="ai"
            )
            return
        if shutil.which("ollama") is None:
            console.say(
                "ollama not found in PATH; skipping post-apply model sync", label="ai"
            )
            return
        console.say("running post-apply AI model sync...", label="ai")
        if not self._logged(script, "sync"):
            console.warn(
                "ai.sh sync exited with an error; model sync incomplete "
                "(system apply succeeded)",
                label="ai",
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
        script = self.root / "scripts" / "cloud.sh"
        if not script.is_file():
            console.say(
                f"scripts/cloud.sh not found at {script}; skipping replica sync",
                label="replica-sync",
            )
            return
        if shutil.which("rclone") is None:
            console.say(
                "rclone not found in PATH; skipping post-apply replica sync",
                label="replica-sync",
            )
            return
        console.say("running post-apply replica sync...", label="replica-sync")
        if not self._logged(script, "sync"):
            console.warn(
                "cloud.sh sync exited with an error; replica sync incomplete "
                "(system apply succeeded)",
                label="replica-sync",
            )
            self.failed.append("replica-sync")

    def vm(self, *, setup: bool, sync: bool) -> None:
        """Provision the VMs, or refresh their shared config after a successful rebuild."""
        script = self.root / "scripts" / "vm.sh"
        if not script.is_file():
            console.say(
                f"scripts/vm.sh not found at {script}; skipping post-apply VM step",
                label="nucleus-vm",
            )
            return
        if setup:
            console.say(
                "running post-apply VM provisioning (setup)...", label="nucleus-vm"
            )
            if not self._logged(script, "setup", "--accept-gsi-license"):
                console.warn(
                    "vm.sh setup exited with an error; VM setup incomplete "
                    "(system apply succeeded)",
                    label="nucleus-vm",
                )
                self.failed.append("vm")
            return
        if not sync:
            console.say(
                "--no-vm-sync set; skipping post-apply VM config refresh",
                label="nucleus-vm",
            )
            return
        console.say(
            "running post-apply VM config refresh (sync)...", label="nucleus-vm"
        )
        if not self._logged(script, "sync"):
            console.warn(
                "vm.sh sync exited with an error; VM sync incomplete "
                "(system apply succeeded)",
                label="nucleus-vm",
            )
            self.failed.append("vm")

    def gc(self) -> None:
        """Collect caches and generations so a rebuild does not leave them to pile up."""
        script = self.root / "scripts" / "gc.sh"
        if not script.is_file():
            console.say(
                f"scripts/gc.sh not found at {script}; skipping garbage collection",
                label="gc",
            )
            return
        console.say("running post-apply garbage collection...", label="gc")
        if not self._logged(script):
            console.warn(
                "gc.sh exited with an error; GC incomplete (system apply succeeded)",
                label="gc",
            )
            self.failed.append("gc")

    def manual(self, manual_host: str) -> None:
        """Print the target host's manual instructions block after a cross-host apply."""
        if not manual_host:
            return
        manual = self.root / "src" / "hosts" / manual_host / "MANUAL.md"
        if not manual.is_file():
            return
        print()
        print(manual.read_text(encoding="utf-8"), end="")
        print()

    def _logged(self, script: Path, *arguments: str) -> bool:
        """Run one step whose output also lands in the apply log file."""
        return (
            stream.tee(
                ("bash", str(script), *arguments),
                log=self._log_file(),
                env=self._environment(),
            )
            == 0
        )

    def _environment(self) -> dict[str, str]:
        """Return this process's environment with the live checkout recorded."""
        environment = dict(os.environ)
        environment["NUCLEUS_REPO_ROOT"] = str(self.root)
        return environment

    def _log_file(self) -> Path:
        """Return this run's app-wide log file, named once and created on first use."""
        if self.log is None:
            stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
            self.log = env.log_dir(self.root) / f"apply-{stamp}.log"
        return self.log


def run(
    root: Path,
    *,
    ai_sync: bool = True,
    replica_sync: bool = False,
    vm_sync: bool = True,
    vm_setup: bool = False,
    manual_host: str = "",
) -> PostApply:
    """Run every post-apply step in the shell's order and record the failures."""
    steps = _Steps(root)
    steps.jellyfin()
    steps.models(enabled=ai_sync)
    steps.replica(enabled=replica_sync)
    steps.vm(setup=vm_setup, sync=vm_sync)
    steps.gc()
    steps.manual(manual_host)
    return PostApply(ok=not steps.failed, failed=tuple(steps.failed))
