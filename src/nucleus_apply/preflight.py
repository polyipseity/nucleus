"""Guards that run before any phase: the root refusal and the secrets setup.

The live-checkout re-exec keeps one property: a store snapshot would otherwise
run the phase code frozen at build time rather than the checkout being applied.
"""

import os
import sys
from collections.abc import Sequence
from pathlib import Path

from nucleus.core import sops, stream, sudo
from nucleus.core.command import command_argv
from nucleus.core.progress import Progress
from nucleus_apply import console, env, stages

"""Public API of this module."""
__all__ = (
    "ensure_live_checkout",
    "ensure_not_root",
    "install_host_keys",
    "linux_builder",
    "stop_linux_builder",
)

"""The label every pre-flight line carries."""
_LABEL = "apply"

"""The label every SSH host-key line and child carries."""
_SSH_LABEL = "ssh"

"""The bootstrap that imports the live checkout's package instead of the running one."""
_BOOTSTRAP = """import sys
sys.path.insert(0, sys.argv[1] + "/src")
from nucleus import Invocation
from nucleus_apply import main
raise SystemExit(main(Invocation("apply", tuple(sys.argv[2:]), frozenset(), {})))
"""

"""The package file that proves the checkout carries the live command."""
_LIVE_MARKER = Path("src") / "nucleus_apply" / "__init__.py"

"""The host key an apply pre-flight creates before it can derive the age identity."""
_HOST_KEY = Path("/etc/ssh/ssh_host_ed25519_key")


def ensure_not_root(
    *, report: stream.Report | None = None, stage: str = "pre-apply"
) -> None:
    """Refuse to run as root, because the git ownership and sudo prompts assume a user."""
    if env.is_root(report=report, stage=stage):
        console.error(
            "this command must not be run as root, run as a regular user, "
            "sudo is used internally when needed"
        )


def ensure_live_checkout(root: Path, arguments: Sequence[str]) -> None:
    """Re-exec from the checkout's own package so the applied tree is the running code.

    ``arguments`` are this command's arguments, in the order the caller gave
    them. The child replays exactly that list, so a leading flag survives the
    handover. Reading ``sys.argv`` instead cannot work, because the entry points
    onto this module lay their arguments out differently: the ``nucleus``
    console script puts the command name at ``sys.argv[1]``, while the
    ``python3 -c`` shims put a source path there and no command name at all.
    """
    live = root / _LIVE_MARKER
    running = Path(__file__).resolve().with_name("__init__.py")
    if not live.is_file() or live.resolve() == running:
        return
    os.execv(
        sys.executable,
        [sys.executable, "-c", _BOOTSTRAP, str(root), *arguments],
    )


def install_host_keys(
    root: Path,
    *,
    prefix: tuple[str, ...],
    report: stream.Report | None = None,
    stage: str = "pre-apply",
    progress: Progress | None = None,
) -> None:
    """Generate the host SSH key when missing, then register its age recipient.

    WHY sudo: ``/etc/ssh`` is root-owned, so ``ssh-keygen -A`` needs the
    privilege apply escalates for. PATH is forwarded because sudo resets it and
    the Nix openssh binary must be the one found.

    Raises:
        console.ApplyError: When the generation fails or leaves no key.
    """
    if not _HOST_KEY.is_file():
        console.say(
            f"{_HOST_KEY} not found, generating SSH host keys...", label=_SSH_LABEL
        )
        completed = stream.run(
            (
                *prefix,
                "env",
                f"PATH={os.environ['PATH']}",
                "ssh-keygen",
                "-A",
            ),
            display=stream.Display.LIVE,
            label=_SSH_LABEL,
            env=sudo.with_noninteractive_env({}),
            check=False,
            report=report,
            stage=stage,
            progress=progress,
        )
        if not completed.ok:
            console.die(
                "ssh-keygen -A failed, cannot generate SSH host keys", label=_SSH_LABEL
            )
        if not _HOST_KEY.is_file():
            console.die(
                f"ssh-keygen -A completed but {_HOST_KEY} is still absent.",
                label=_SSH_LABEL,
            )
        console.say("SSH host keys generated successfully.", label=_SSH_LABEL)
    try:
        sops.register_machine_age_key(
            root, report=report, stage=stage, progress=progress
        )
    except sops.RecipientError as cause:
        console.error(str(cause), label=stages.SOPS.name)


def linux_builder(
    root: Path,
    *,
    report: stream.Report | None = None,
    stage: str = "pre-apply",
    progress: Progress | None = None,
) -> bool:
    """Start the linux-builder when ``svc`` knows it, returning whether this call did."""
    if stream.run(
        command_argv(root / "src", "svc", "status", "linux-builder"),
        display=stream.Display.LIVE,
        label="",
        env=sudo.with_noninteractive_env({}),
        check=False,
        report=report,
        stage=stage,
        progress=progress,
    ).ok:
        return False
    console.notice("starting linux-builder, takes ~30-60s...", label="linux-builder")
    if stream.run(
        command_argv(root / "src", "svc", "start", "linux-builder"),
        display=stream.Display.LIVE,
        label="",
        env=sudo.with_noninteractive_env({}),
        check=False,
        report=report,
        stage=stage,
        progress=progress,
    ).ok:
        return True
    console.warn(
        "failed to start linux-builder, builds may fail", label="linux-builder"
    )
    return False


def stop_linux_builder(
    root: Path,
    *,
    report: stream.Report | None = None,
    stage: str = "pre-apply",
    progress: Progress | None = None,
) -> None:
    """Stop the linux-builder after the apply that started it."""
    stream.run(
        command_argv(root / "src", "svc", "stop", "linux-builder"),
        display=stream.Display.LIVE,
        label="",
        env=sudo.with_noninteractive_env({}),
        check=False,
        report=report,
        stage=stage,
        progress=progress,
    )
