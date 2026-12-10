"""Guards that run before any phase: the root refusal and the secrets setup.

The shell checked these at the top of ``main``; the live-checkout re-exec keeps
one property the shell had for free, because a store snapshot would otherwise
run the phase code frozen at build time rather than the checkout being applied.
"""

import os
import sys
from collections.abc import Sequence
from pathlib import Path

from nucleus.core import process, sops
from nucleus.core.command import command_argv
from nucleus_apply import console, env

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

"""The bootstrap that imports the live checkout's package instead of the running one."""
_BOOTSTRAP = """import sys
sys.path.insert(0, sys.argv[1] + "/src")
from nucleus import Invocation
from nucleus_apply import main
raise SystemExit(main(Invocation("apply", tuple(sys.argv[2:]), frozenset(), {})))
"""

"""The package file that proves the checkout carries the ported command."""
_LIVE_MARKER = Path("src") / "nucleus_apply" / "__init__.py"


def ensure_not_root() -> None:
    """Refuse to run as root, because the git ownership and sudo prompts assume a user."""
    if env.is_root():
        sys.stderr.write(
            "error: this script must not be run as root. Run as a regular user "
            "(sudo is used internally when needed).\n"
        )
        raise console.ApplyError("", 1)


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


def install_host_keys(root: Path) -> None:
    """Generate the host SSH key when missing, then register its age recipient."""
    script = root / "src" / "scripts" / "secrets" / "generate-ssh-host-key.sh"
    if script.is_file():
        completed = process.run((str(script),), check=False)
        if not completed.ok:
            raise console.ApplyError("", completed.returncode)
    try:
        sops.register_machine_age_key(root)
    except sops.RecipientError as cause:
        console.error(str(cause), label="sops")


def linux_builder(root: Path) -> bool:
    """Start the linux-builder when ``svc`` knows it, returning whether this call did."""
    if process.run(
        command_argv(root / "src", "svc", "status", "linux-builder"), check=False
    ).ok:
        return False
    console.notice("starting linux-builder (takes ~30-60s)...", label="linux-builder")
    if process.run(
        command_argv(root / "src", "svc", "start", "linux-builder"), check=False
    ).ok:
        return True
    console.warn(
        "failed to start linux-builder; builds may fail", label="linux-builder"
    )
    return False


def stop_linux_builder(root: Path) -> None:
    """Stop the linux-builder after the apply that started it."""
    process.run(command_argv(root / "src", "svc", "stop", "linux-builder"), check=False)
