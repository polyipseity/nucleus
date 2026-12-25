"""The post-apply steps: model, replica, VM, and GC refreshes after a rebuild.

Each step is best-effort by design. The system apply already succeeded, so one
failed refresh warns and is named in the recorded failure list instead of
failing the whole apply.
"""

import os
import shutil
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from nucleus.core import stream
from nucleus.core.command import command_argv
from nucleus_apply import console, env, jellyfin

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
    """One post-apply pass: the checkout, the failures so far, and the shared log."""

    root: Path
    failed: list[str] = field(default_factory=list)
    log: Path | None = None

    def jellyfin(self) -> None:
        """Sync the Jellyfin mirror from every user's declarations, best effort."""
        try:
            jellyfin.sync(self.root)
        except console.ApplyError as error:
            console.warn(
                f"Jellyfin sync failed: {error} (system apply succeeded)",
                label="jellyfin-sync",
            )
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
        console.say("running post-apply AI model sync...", label="ai")
        if not self._logged(self._command("ai", "sync")):
            console.warn(
                "nucleus ai sync exited with an error; model sync incomplete "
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
        if shutil.which("rclone") is None:
            console.say(
                "rclone not found in PATH; skipping post-apply replica sync",
                label="replica-sync",
            )
            return
        console.say("running post-apply replica sync...", label="replica-sync")
        if not self._logged(self._command("cloud", "sync")):
            console.warn(
                "nucleus cloud sync exited with an error; replica sync incomplete "
                "(system apply succeeded)",
                label="replica-sync",
            )
            self.failed.append("replica-sync")

    def vm(self, *, setup: bool, sync: bool) -> None:
        """Provision the VMs, or refresh their shared config after a successful rebuild."""
        if setup:
            console.say(
                "running post-apply VM provisioning (setup)...", label="nucleus vm"
            )
            if not self._logged(self._command("vm", "setup", "--accept-gsi-license")):
                console.warn(
                    "nucleus vm setup exited with an error; VM setup incomplete "
                    "(system apply succeeded)",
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
        console.say(
            "running post-apply VM config refresh (sync)...", label="nucleus vm"
        )
        if not self._logged(self._command("vm", "sync")):
            console.warn(
                "nucleus vm sync exited with an error; VM sync incomplete "
                "(system apply succeeded)",
                label="nucleus vm",
            )
            self.failed.append("vm")

    def gc(self) -> None:
        """Collect caches and generations so a rebuild does not leave them to pile up."""
        console.say("running post-apply garbage collection...", label="gc")
        if not self._logged(self._command("gc")):
            console.warn(
                "nucleus gc exited with an error; GC incomplete "
                "(system apply succeeded)",
                label="gc",
            )
            self.failed.append("gc")

    def manual(self, manual_host: str) -> None:
        """Print the target host's manual instructions block after a cross-host apply."""
        relative = _MANUAL_PATHS.get(manual_host)
        if relative is None:
            return
        manual = self.root / relative
        if not manual.is_file():
            return
        print()
        print(manual.read_text(encoding="utf-8"), end="")
        print()

    def _command(self, command: str, *arguments: str) -> tuple[str, ...]:
        """Return the child argv that runs one nucleus command from this checkout."""
        return command_argv(self.root / "src", command, *arguments)

    def _logged(self, argv: tuple[str, ...]) -> bool:
        """Run one step whose output also lands in the apply log file."""
        return stream.run(
            argv,
            display=stream.Display.LIVE,
            label="post-apply",
            env=self._environment(),
            log=self._log_file(),
            merge=True,
            check=False,
        ).ok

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
    """Run every post-apply step in its fixed order and record the failures."""
    steps = _Steps(root)
    steps.jellyfin()
    steps.models(enabled=ai_sync)
    steps.replica(enabled=replica_sync)
    steps.vm(setup=vm_setup, sync=vm_sync)
    steps.gc()
    steps.manual(manual_host)
    return PostApply(ok=not steps.failed, failed=tuple(steps.failed))
