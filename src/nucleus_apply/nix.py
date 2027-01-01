"""Nix invocations for ``nucleus apply``, including the one-shot eval-cache repair.

Every child here is built as an argv sequence and run through
:func:`nucleus.core.stream.run`, so a long build keeps printing while its
stderr stays available for the signature check. The repair's ordering is
:func:`nucleus.core.nix.run_repairing_eval_cache`, shared with the script-facing
``nucleus utils shell run-nix``.
"""

import os
import shlex
from collections.abc import Sequence
from pathlib import Path
from typing import NoReturn

from nucleus.core import process, stream, sudo
from nucleus.core.nix import (
    flake_input_nixpkgs_installable,
    repair_config,
    run_repairing_eval_cache,
)
from nucleus.core.progress import Progress
from nucleus_apply import env
from nucleus_apply.console import ApplyError, error, warn

"""Public API of this module."""
__all__ = (
    "argv",
    "expired",
    "run",
)

"""The colour environment the escalated command forwards unchanged."""
_COLOR_VARIABLES = ("FORCE_COLOR", "NO_COLOR", "CLICOLOR_FORCE", "TERM")


def run(
    root: Path,
    arguments: Sequence[str],
    *,
    as_root: bool,
    prefix: tuple[str, ...],
    watch: stream.LockWatch | None = None,
    label: str,
    report: stream.Report | None = None,
    stage: str = "",
    progress: Progress | None = None,
) -> process.Completed:
    """Run ``nix arguments`` and return its completed result, repairing the eval cache once.

    A non-zero status whose stderr carries the keep-derivations GC signature is
    retried once with ``eval-cache = false``, and only then. ``label`` is the
    child's console label, empty for a nucleus child that labels its own lines.
    ``progress`` is the stage progress a hidden stage shares with every child.
    """
    pinned = _nixpkgs(root, label=label, report=report, stage=stage)

    def attempt(repair: bool) -> process.Completed:
        """Run one attempt with the configuration that attempt needs."""
        return _attempt(
            root,
            arguments,
            as_root=as_root,
            repair=repair,
            prefix=prefix,
            watch=watch,
            nixpkgs=pinned,
            label=label,
            report=report,
            stage=stage,
            progress=progress,
        )

    return run_repairing_eval_cache(attempt, warn=warn)


def argv(
    root: Path,
    arguments: Sequence[str],
    *,
    as_root: bool,
    prefix: tuple[str, ...],
    config: str | None = None,
    nixpkgs: str | None = None,
    label: str = "",
    report: stream.Report | None = None,
    stage: str = "",
) -> tuple[str, ...]:
    """Return the command line for one Nix invocation.

    The unprivileged form resolves ``<nixpkgs>`` in this process and passes it
    as ``NIX_PATH``; the privileged one forwards the same value, the colour
    setting, and ``NIX_CONFIG`` through ``sudo -H env`` so a root-owned HOME
    never inherits the user's.
    """
    resolved = (
        nixpkgs
        if nixpkgs is not None
        else _nixpkgs(root, label=label, report=report, stage=stage)
    )
    if not as_root:
        return ("nix", "--option", "warn-dirty", "false", *arguments)
    escalated = [
        f"{sudo.NONINTERACTIVE_ENV}=1",
        f"NIX_CONFIG={config if config is not None else _config()}",
    ]
    escalated.append(f"NIX_PATH=nixpkgs={resolved}")
    escalated.extend(f"{name}={os.environ.get(name, '')}" for name in _COLOR_VARIABLES)
    return (
        *prefix,
        "-H",
        "env",
        *escalated,
        "nix",
        "--option",
        "warn-dirty",
        "false",
        *arguments,
    )


def _nixpkgs(
    root: Path,
    *,
    label: str,
    report: stream.Report | None = None,
    stage: str = "",
) -> str:
    """Return the flake-locked nixpkgs path, failing loudly when the eval cannot answer."""
    pinned = os.environ.get(env.PIN_ENV)
    if bool(pinned):
        return pinned
    installable = flake_input_nixpkgs_installable(root)
    try:
        completed = stream.run(
            ("nix", "eval", "--raw", "--impure", installable),
            display=stream.Display.HIDDEN,
            reason=stream.HiddenReason.PROTOCOL,
            label=label,
            env=sudo.with_noninteractive_env({}),
            check=True,
            report=report,
            stage=stage,
        )
    except process.CommandFailed as failure:
        detail = failure.completed.stderr.strip() or str(failure)
        raise ApplyError(
            f"cannot resolve the flake-locked nixpkgs path from {installable}: {detail}"
        ) from failure
    if not completed.stdout.strip():
        raise ApplyError(
            f"cannot resolve the flake-locked nixpkgs path from {installable}: empty output"
        )
    return completed.stdout.rstrip("\n")


def _attempt(
    root: Path,
    arguments: Sequence[str],
    *,
    as_root: bool,
    repair: bool,
    prefix: tuple[str, ...],
    watch: stream.LockWatch | None = None,
    nixpkgs: str | None = None,
    label: str,
    report: stream.Report | None = None,
    stage: str = "",
    progress: Progress | None = None,
) -> process.Completed:
    """Run one attempt with the configuration that attempt needs.

    The privileged form embeds the configuration in ``sudo env``, so the retry
    line reaches it through the argv rather than through this process's copy.
    """
    config = repair_config(_config()) if repair else _config()
    environment = sudo.with_noninteractive_env(dict(os.environ))
    environment["NIX_CONFIG"] = config
    resolved = (
        nixpkgs
        if nixpkgs is not None
        else _nixpkgs(root, label=label, report=report, stage=stage)
    )
    if not as_root:
        environment["NIX_PATH"] = f"nixpkgs={resolved}"
    return stream.run(
        argv(
            root,
            arguments,
            as_root=as_root,
            prefix=prefix,
            config=config,
            nixpkgs=resolved,
            label=label,
            report=report,
            stage=stage,
        ),
        display=stream.Display.LIVE,
        label=label,
        env=environment,
        watch=watch,
        check=False,
        report=report,
        stage=stage,
        progress=progress,
    )


def _config() -> str:
    """Return this process's ``NIX_CONFIG``, which activation may have set itself."""
    return os.environ.get("NIX_CONFIG", "")


def expired(wait: stream.WaitExpired) -> NoReturn:
    """Report the observed store-lock wait and end the run with status 124."""
    error(
        f"Nix store lock wait exceeded {wait.deadline}s after {wait.waited}s "
        f"for {shlex.join(wait.argv)}, last output {wait.last_output_age:.0f}s ago, "
        "aborting the command, raise NUCLEUS_STORE_LOCK_DEADLINE to allow a longer wait",
        code=124,
    )
