"""Nix invocations for ``nucleus apply``, including the one-shot eval-cache repair.

Every child here is built as an argv sequence and run through
:func:`nucleus.core.stream.run`, so a long build keeps printing while its
stderr stays available for the signature check. The repair's ordering is
:func:`nucleus.core.nix.run_repairing_eval_cache`, shared with the script-facing
``nucleus utils shell run-nix``.
"""

import os
import shlex
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import NoReturn

from nucleus.core import nix as eval_cache
from nucleus.core import process, stream
from nucleus_apply import env
from nucleus_apply.console import ApplyError, error, warn

"""Public API of this module."""
__all__ = (
    "argv",
    "expired",
    "run",
)

"""The installable this command evaluates for the flake-locked nixpkgs path."""
_PIN_INSTALLABLE = "#{self.flakeInputs.nixpkgs.outPath}"

"""The colour environment the escalated command forwards unchanged."""
_COLOR_VARIABLES = ("FORCE_COLOR", "NO_COLOR", "CLICOLOR_FORCE", "TERM")


def run(
    root: Path,
    arguments: Sequence[str],
    *,
    as_root: bool,
    watch: stream.LockWatch | None = None,
    report: stream.Report | None = None,
    stage: str = "",
) -> int:
    """Run ``nix arguments`` and return its status, repairing the eval cache once.

    A non-zero status whose stderr carries the keep-derivations GC signature is
    retried once with ``eval-cache = false``, and only then.
    """
    pinned = _nixpkgs(as_root, report=report, stage=stage)

    def attempt(repair: bool) -> process.Completed:
        """Run one attempt with the configuration that attempt needs."""
        return _attempt(
            root,
            arguments,
            as_root=as_root,
            repair=repair,
            watch=watch,
            nixpkgs=pinned,
            report=report,
            stage=stage,
        )

    return eval_cache.run_repairing_eval_cache(attempt, warn=warn)


def argv(
    root: Path,
    arguments: Sequence[str],
    *,
    as_root: bool,
    config: str | None = None,
    nixpkgs: str | None = None,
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
        else _nixpkgs(as_root, report=report, stage=stage)
    )
    if not as_root:
        return ("nix", "--option", "warn-dirty", "false", *arguments)
    escalated = [f"NIX_CONFIG={config if config is not None else _config()}"]
    escalated.append(f"NIX_PATH=nixpkgs={resolved}")
    escalated.extend(f"{name}={os.environ.get(name, '')}" for name in _COLOR_VARIABLES)
    return (
        "sudo",
        "-n",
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
    as_root: bool,
    *,
    report: stream.Report | None = None,
    stage: str = "",
) -> str:
    """Return the flake-locked nixpkgs path, failing loudly when the eval cannot answer."""
    pinned = os.environ.get(env.PIN_ENV)
    if bool(pinned):
        return pinned
    evaluation = ["eval", "--raw", "--impure", _PIN_INSTALLABLE]
    if as_root:
        evaluation.extend(("--apply", "p: p"))
    try:
        completed = stream.run(
            ("nix", *evaluation),
            display=stream.Display.LIVE,
            label="apply",
            check=True,
            out=sys.stderr,
            err=sys.stderr,
            report=report,
            stage=stage,
        )
    except process.CommandFailed as failure:
        detail = failure.completed.stderr.strip() or str(failure)
        raise ApplyError(
            f"cannot resolve the flake-locked nixpkgs path outside a flake: {detail}"
        ) from failure
    if not completed.ok:
        detail = completed.stderr.strip() or str(completed.returncode)
        raise ApplyError(
            f"cannot resolve the flake-locked nixpkgs path outside a flake: {detail}"
        )
    if not completed.stdout.strip():
        raise ApplyError("flake-locked nixpkgs evaluation produced an empty store path")
    return completed.stdout.rstrip("\n")


def _attempt(
    root: Path,
    arguments: Sequence[str],
    *,
    as_root: bool,
    repair: bool,
    watch: stream.LockWatch | None = None,
    nixpkgs: str | None = None,
    report: stream.Report | None = None,
    stage: str = "",
) -> process.Completed:
    """Run one attempt with the configuration that attempt needs.

    The privileged form embeds the configuration in ``sudo env``, so the retry
    line reaches it through the argv rather than through this process's copy.
    """
    config = eval_cache.repair_config(_config()) if repair else _config()
    environment = dict(os.environ)
    environment["NIX_CONFIG"] = config
    resolved = (
        nixpkgs
        if nixpkgs is not None
        else _nixpkgs(as_root, report=report, stage=stage)
    )
    if not as_root:
        environment["NIX_PATH"] = f"nixpkgs={resolved}"
    return stream.run(
        argv(
            root,
            arguments,
            as_root=as_root,
            config=config,
            nixpkgs=resolved,
            report=report,
            stage=stage,
        ),
        display=stream.Display.LIVE,
        label="apply",
        env=environment,
        watch=watch,
        check=False,
        report=report,
        stage=stage,
    )


def _config() -> str:
    """Return this process's ``NIX_CONFIG``, which activation may have set itself."""
    return os.environ.get("NIX_CONFIG", "")


def expired(wait: stream.WaitExpired) -> NoReturn:
    """Report the observed store-lock wait and end the run with status 124."""
    error(
        f"Nix store lock wait exceeded {wait.deadline}s after {wait.waited}s "
        f"for {shlex.join(wait.argv)}; last output {wait.last_output_age:.0f}s ago; "
        "aborting the command (NUCLEUS_STORE_LOCK_DEADLINE)",
        code=124,
    )
