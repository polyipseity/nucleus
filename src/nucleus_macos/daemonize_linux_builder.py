"""Keep the NixOS builder VM running under Apple Virtualization.framework.

The daemon becomes ``create-builder``, which boots the VM and stays in the
foreground under launchd.

WHY create-builder is resolved from ``/nix/store`` at runtime rather than carried
as a runtime input: the daemon wrapper, create-builder, the NixOS VM, the
linux-builder module, and this daemon form a cycle. The first
``*-create-builder`` in the store wins, and the previous output stays alive
through its own GC roots. Note that create-builder is kept alive by the system
closure (``nix.buildMachines`` references it). If GC ever removes it, this step
fails fatally and the builder must be re-provisioned through ``nucleus-apply``.
"""

import glob
import os
from collections.abc import Sequence
from pathlib import Path

from nucleus_macos import _support

"""Public API of this module."""
__all__ = ("DEFAULT_WORK_DIR", "NAME", "TMPDIR", "run")

"""The activation step name."""
NAME = "macos-daemonize-linux-builder"

"""The label every line from this step carries."""
_LABEL = "linux-builder"

"""The dedicated temporary directory the VM shares its certificates through.

WHY dedicated: macOS auto-cleans the default /tmp after three days of inactivity,
which silently breaks the builder after a long sleep, and create-builder uses
TMPDIR to share TLS certificates with the VM.
"""
TMPDIR = Path("/run/org.nixos.linux-builder")

"""Where create-builder keeps its state when no caller names a directory."""
DEFAULT_WORK_DIR = Path("/Library/Application Support/nucleus/linux-builder")

"""The glob that finds the builder's entry point in the store."""
_BUILDER_GLOB = "/nix/store/*-create-builder"


def _child_env() -> dict[str, str]:
    """Return the variables the child gets, so the parent's is untouched.

    WHY a function and not a module constant: the constant would snapshot
    ``TMPDIR`` at import, so a caller that resolves the directory at run time
    would hand the child the import-time value.

    WHY ``os.execve`` rather than ``os.execv`` after mutating ``os.environ``:
    this process is replaced, but the mutation still edits the mapping that the
    test runner and any later step in the same process would read.
    """
    return {"TMPDIR": str(TMPDIR), "USE_TMPDIR": "1"}


def run(argv: Sequence[str]) -> int:
    """Prepare the temporary directory, then become create-builder.

    ``argv`` may carry the work directory, which launchd passes.
    """
    work_dir = Path(
        os.environ.get("LINUX_BUILDER_WORK_DIR")
        or (argv[0] if argv else str(DEFAULT_WORK_DIR))
    )
    _support.remove_tree(TMPDIR, _LABEL)
    _support.create_directory(TMPDIR, _LABEL, False)
    _support.create_directory(work_dir, _LABEL, False)
    builder = _create_builder()
    if builder is None:
        _support.fail(_LABEL, "create-builder not found in /nix/store")
    # WHY exec: launchd must supervise the builder itself, not a wrapper, so its
    # restart policy and the process tree stay correct. An exec also means the
    # temporary directory is never removed on the way out, which is why nothing
    # installs an exit cleanup here.
    os.execve(str(builder), [str(builder)], {**os.environ, **_child_env()})
    _support.fail(_LABEL, "create-builder could not be started")


def _create_builder() -> Path | None:
    """Return the first executable create-builder in the store, if any."""
    for candidate in sorted(glob.glob(_BUILDER_GLOB)):
        path = Path(candidate) / "bin/create-builder"
        if path.is_file() and os.access(path, os.X_OK):
            return path
    return None
