"""Nix invocations for ``nucleus apply``, including the one-shot eval-cache repair.

Every child here is built as an argv sequence and run through
:func:`nucleus_apply.stream.forward`, so a long build keeps printing while its
stderr stays available for the signature check.
"""

import os
import subprocess
from collections.abc import Sequence
from pathlib import Path

from nucleus.core import process
from nucleus_apply import env, stream
from nucleus_apply.console import warn

"""Public API of this module."""
__all__ = (
    "SudoKeepalive",
    "argv",
    "keepalive",
    "run",
)

"""The ``<nixpkgs>`` path used when the flake-input eval yields nothing."""
_PLACEHOLDER_NIXPKGS = "/nix/store/placeholder-nixpkgs"

"""The eval installable the shell asked for; ``lib.sh``'s own spelling."""
_PIN_INSTALLABLE = "#{self.flakeInputs.nixpkgs.outPath}"

"""The stderr signature of the keep-derivations GC defect (NixOS/nix PR #15616)."""
_EVAL_CACHE_SIGNATURE = "don't know how to recreate store derivation"

"""The configuration line the single retry adds."""
_EVAL_CACHE_REPAIR = "eval-cache = false"

"""The colour environment the escalated command forwards unchanged."""
_COLOR_VARIABLES = ("FORCE_COLOR", "NO_COLOR", "CLICOLOR_FORCE", "TERM")


def run(
    root: Path,
    arguments: Sequence[str],
    *,
    as_root: bool,
    deadline: int = 0,
    interval: int = 30,
    marker: str | None = None,
    seen: Path | None = None,
) -> int:
    """Run ``nix arguments`` and return its status, repairing the eval cache once.

    A non-zero status whose stderr carries the keep-derivations GC signature is
    retried once with ``eval-cache = false``; the retry's status replaces the
    first only when it succeeds, exactly as ``run_nix_with_eval_cache_repair``
    reports it.
    """
    first = _attempt(
        root,
        arguments,
        as_root=as_root,
        repair=False,
        deadline=deadline,
        interval=interval,
        marker=marker,
        seen=seen,
    )
    if first.returncode == 0:
        return 0
    if _EVAL_CACHE_SIGNATURE not in first.stderr:
        return first.returncode
    warn(
        f"detected {_EVAL_CACHE_SIGNATURE} (NixOS/nix PR #15616, keep-derivations "
        "GC); retrying once with eval-cache = false"
    )
    retry = _attempt(
        root,
        arguments,
        as_root=as_root,
        repair=True,
        deadline=deadline,
        interval=interval,
        marker=marker,
        seen=seen,
    )
    return 0 if retry.returncode == 0 else first.returncode


def argv(
    root: Path,
    arguments: Sequence[str],
    *,
    as_root: bool,
    config: str | None = None,
) -> tuple[str, ...]:
    """Return the command line for one Nix invocation.

    The unprivileged form resolves ``<nixpkgs>`` in this process and passes it
    as ``NIX_PATH``; the privileged one forwards the same value, the colour
    setting, and ``NIX_CONFIG`` through ``sudo -H env`` so a root-owned HOME
    never inherits the user's.
    """
    nixpkgs = _nixpkgs(as_root)
    if not as_root:
        return ("nix", "--option", "warn-dirty", "false", *arguments)
    escalated = [f"NIX_CONFIG={config if config is not None else _config()}"]
    escalated.append(f"NIX_PATH=nixpkgs={nixpkgs}")
    escalated.extend(f"{name}={os.environ.get(name, '')}" for name in _COLOR_VARIABLES)
    return (
        "sudo",
        "-H",
        "env",
        *escalated,
        "nix",
        "--option",
        "warn-dirty",
        "false",
        *arguments,
    )


def keepalive() -> "SudoKeepalive":
    """Prompt for the sudo password once and start the timestamp refresher."""
    return SudoKeepalive().start()


class SudoKeepalive:
    """The background ``sudo -n true`` loop that keeps a long build authenticated."""

    def __init__(self) -> None:
        """Hold no child until :meth:`start` runs."""
        self._child: subprocess.Popen[str] | None = None

    def start(self) -> "SudoKeepalive":
        """Refresh the sudo timestamp now, then every 55 seconds until stopped."""
        process.run(("sudo", "-v"), check=False)
        script = (
            f"while kill -0 {os.getpid()} 2>/dev/null; do sleep 55; sudo -n true; done"
        )
        self._child = subprocess.Popen[str](
            ("/bin/sh", "-c", script),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        return self

    def stop(self) -> None:
        """End the refresher; a child that already exited is not an error."""
        if self._child is None:
            return
        self._child.terminate()
        try:
            self._child.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self._child.kill()
            self._child.wait()
        self._child = None


def _nixpkgs(as_root: bool) -> str:
    """Return the flake-locked nixpkgs path, or the placeholder the shell used.

    WHY the fallback: the shell wrapped this eval in ``$(... || echo
    /nix/store/placeholder-nixpkgs)``, and a flake-ref build never reads
    ``<nixpkgs>``; the eval is a hint, so its failure is not a build failure.
    """
    pinned = os.environ.get(env.PIN_ENV)
    if pinned:
        return pinned
    evaluation = ["eval", "--raw", "--impure", _PIN_INSTALLABLE]
    if as_root:
        evaluation.extend(("--apply", "p: p"))
    completed = process.run(("nix", *evaluation), check=False)
    if completed.ok and completed.stdout:
        return completed.stdout.rstrip("\n")
    return _PLACEHOLDER_NIXPKGS


def _attempt(
    root: Path,
    arguments: Sequence[str],
    *,
    as_root: bool,
    repair: bool,
    deadline: int = 0,
    interval: int = 30,
    marker: str | None = None,
    seen: Path | None = None,
) -> process.Completed:
    """Run one attempt with the configuration that attempt needs.

    The privileged form embeds the configuration in ``sudo env``, so the retry
    line reaches it through the argv rather than through this process's copy.
    """
    config = _repair_config(_config()) if repair else _config()
    environment = dict(os.environ)
    environment["NIX_CONFIG"] = config
    if not as_root:
        environment["NIX_PATH"] = f"nixpkgs={_nixpkgs(as_root=False)}"
    return stream.forward(
        argv(root, arguments, as_root=as_root, config=config),
        env=environment,
        deadline=deadline,
        interval=interval,
        marker=marker,
        seen=seen,
    )


def _config() -> str:
    """Return this process's ``NIX_CONFIG``, which activation may have set itself."""
    return os.environ.get("NIX_CONFIG", "")


def _repair_config(current: str) -> str:
    """Return ``NIX_CONFIG`` with the eval-cache line appended."""
    if current:
        return f"{current}\n{_EVAL_CACHE_REPAIR}"
    return _EVAL_CACHE_REPAIR
