"""The one bootstrap child runner, its report, and bounded failure hint."""

from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Protocol, TextIO

from nucleus.core import process, stream

"""Public API of the bootstrap child runner module."""
__all__ = ("Runner", "report", "runner")

"""The one internal bootstrap stage that selects child visibility."""
_STAGE = "deps"

"""The guidance printed after a hidden child failure tail."""
_FAILURE_HINT = "run again with --verbose for full output"


class Runner(Protocol):
    """A child runner seeded from ``stream.run`` with bound report and stage."""

    def __call__(
        self,
        argv: Sequence[str],
        *,
        display: stream.Display,
        label: str,
        reason: stream.HiddenReason | None = None,
        shown_argv: Sequence[str] | None = None,
        shown_input: str | None = None,
        cwd: Path | None = None,
        env: Mapping[str, str] | None = None,
        unset_env: Sequence[str] = (),
        input: str | None = None,
        timeout: float | None = None,
        watch: stream.LockWatch | None = None,
        check: bool = False,
        stdio: stream.Stdio = stream.Stdio.PIPE,
        log: Path | None = None,
        merge: bool = False,
        out: TextIO | None = None,
        err: TextIO | None = None,
    ) -> process.Completed:
        """Run one bootstrap child with the bound report and ``deps`` stage."""
        ...


def report(verbose: bool) -> stream.Report:
    """Return the logless bootstrap report for the boolean verbosity flag."""
    selected = (_STAGE,) if verbose else ()
    return stream.Report.for_command(
        (_STAGE,),
        selected,
        None,
        failure_hint=_FAILURE_HINT,
    )


def runner(report: stream.Report) -> Runner:
    """Return a child callable binding ``report`` and the stage to ``stream.run``."""

    def run_child(
        argv: Sequence[str],
        *,
        display: stream.Display,
        label: str,
        reason: stream.HiddenReason | None = None,
        shown_argv: Sequence[str] | None = None,
        shown_input: str | None = None,
        cwd: Path | None = None,
        env: Mapping[str, str] | None = None,
        unset_env: Sequence[str] = (),
        input: str | None = None,
        timeout: float | None = None,
        watch: stream.LockWatch | None = None,
        check: bool = False,
        stdio: stream.Stdio = stream.Stdio.PIPE,
        log: Path | None = None,
        merge: bool = False,
        out: TextIO | None = None,
        err: TextIO | None = None,
    ) -> process.Completed:
        """Run one bootstrap child with the bound report and ``deps`` stage."""
        return stream.run(
            argv,
            display=display,
            label=label,
            reason=reason,
            shown_argv=shown_argv,
            shown_input=shown_input,
            cwd=cwd,
            env=env,
            unset_env=unset_env,
            input=input,
            timeout=timeout,
            watch=watch,
            check=check,
            stdio=stdio,
            log=log,
            merge=merge,
            out=out,
            err=err,
            stage=_STAGE,
            report=report,
        )

    return run_child
