"""Step 05: every suite under ``tests/scripts`` runs and reports its tally.

Discovery is one name match over the directory, so a new suite is picked up
without a list to edit, and the host decides which of the two shells' suites the
match offers. The three framework suites run first because a break in the runner
or the tally library explains every later failure. Each suite is captured rather
than streamed, for two reasons: the tally has to be read from the capture, and a
failing suite is not run a second time just to show output that ``--quiet``
suppressed.

The shell step ran the non-priority suites through an ``xargs`` job pool and
reported them in a second format, and its wall-time table covered only that
pool. This runner starts one suite at a time, reports every suite the way the
framework suites were reported, and times every suite, which is the same table
without the gap.

The declared tools are the ones the discovered suites start: an interpreter per
extension, then whatever the suites of that extension invoke for themselves. The
table below is what discovery and the declaration both read, so the step never
demands a tool its own run would not use, and a missing one still surfaces before
the sweep instead of partway through it.
"""

import os
import sys
import time
from pathlib import Path

from nucleus.core import stream
from nucleus.core.platform_ import Host, current_host
from nucleus.core.steps import call, tally
from nucleus.core.tree import Tree, TreeError
from nucleus_test import report
from nucleus_test.registration import RunContext, register_step

"""Public API of this module."""
__all__ = ("run",)

"""The step's stable id."""
_ID = "script-and-framework-tests"

"""The step's position in the run."""
_NUMBER = 5

"""The step's display name."""
_NAME = "Script and framework tests"

"""WHY 3.0: Ubuntu was killed at 600 s inside the writing-lint suite and macOS
reached 900 s with 121 of 174 suites finished, so the 600 s base is not enough
for a cold whole-tree sweep on either POSIX host."""
_MULTIPLIER = 3.0

"""The suites whose failure explains the rest, in the order they must run."""
_PRIORITY = ("test-lib-unit-tests",)

"""The directory every discovered suite lives under."""
_DIRECTORY = "tests/scripts"

"""The suite extensions each host discovers.

WHY the host decides: this repository keeps bash on the POSIX hosts and
PowerShell on Windows (``AGENTS.md``), so a ``*-tests.sh`` suite is not a suite
Windows can run. The interpreter a suite starts follows its extension, so this
table is also what the declared tools read and the two cannot disagree about
which suites a host starts.
"""
_EXTENSIONS: dict[Host, tuple[str, ...]] = {
    Host.MACOS: (".sh", ".ps1"),
    Host.LINUX: (".sh", ".ps1"),
    Host.WINDOWS: (".ps1",),
}

"""The tools one suite of each extension starts: its interpreter, then its own."""
_TOOLS: dict[str, tuple[str, ...]] = {
    ".sh": ("bash", "check-jsonschema", "find", "jq", "uv", "xargs"),
    ".ps1": ("pwsh",),
}

"""How many capture lines the failure report shows before it elides the middle."""
_FULL_LINES = 40

"""How many capture lines the failure report shows from each end when it elides."""
_EDGE_LINES = 20


def run(context: RunContext, paths: tuple[str, ...]) -> int:
    """Run every discovered suite and return 1 when any of them failed.

    ``paths`` is unused: ``nucleus test`` takes no positional argument.
    """
    del paths
    # WHY: the configuration eval exports the throwaway CI key overrides when it
    # runs, and a suite that asserts the documented default root must not inherit
    # them. The shell step cleared them for the same reason.
    os.environ.pop("NUCLEUS_MACHINE_AGE_KEY_FILE", None)
    os.environ.pop("NUCLEUS_SOPS_NIX_FILE", None)
    suites = _discover(context)
    report.print_step_message(context, "--- discovered script tests ---")
    timings: list[tuple[float, str]] = []
    failures: list[str] = []
    not_run: tuple[Path, ...] = ()
    for index, suite in enumerate(suites):
        report.print_step_message(context, f"running {suite.name}")
        started = time.monotonic()
        try:
            reason = _run_suite(context, suite)
        except TimeoutError:
            # WHY the step stops and names the suite here: every suite shares the
            # step's one deadline, so the suite that reached it has spent what was
            # left. The step's own timeout message named nothing, which left the
            # runner unable to say what hung. Starting the rest with nothing left
            # would report each of them as another timeout and bury the culprit.
            # WHY no per-suite share: ``nucleus-app-layout-tests.sh`` takes 203 s
            # against a 10 s mean here, so a share derived from the suite count
            # fails a legitimate suite instead of a hung one.
            elapsed = time.monotonic() - started
            timings.append((elapsed, suite.name))
            failures.append(f"{suite} (timed out after {elapsed:.1f} s)")
            not_run = suites[index + 1 :]
            break
        timings.append((time.monotonic() - started, suite.name))
        if reason is not None:
            failures.append(f"{suite} ({reason})")
    if not_run:
        failures.append(f"deadline spent; discovered suites not run: {len(not_run)}")
    if timings:
        report.print_step_message(context, "suite wall times (slowest first):")
        for seconds, name in sorted(timings, key=lambda timing: -timing[0]):
            report.print_raw(f"{seconds:6.1f} s  {name}\n")
    if failures:
        report.print_step_error(context, "FAILED script tests:")
        for failure in failures:
            report.print_raw(f"{failure}\n")
        return 1
    return 0


def _names(host: Host) -> tuple[str, ...]:
    """Return the suite name patterns discovery takes on ``host``."""
    return tuple(f"*-tests{extension}" for extension in _EXTENSIONS[host])


def _tools(host: Host) -> tuple[str, ...]:
    """Return every tool the suites ``host`` discovers start, sorted."""
    return tuple(
        sorted({tool for extension in _EXTENSIONS[host] for tool in _TOOLS[extension]})
    )


def _discover(context: RunContext) -> tuple[Path, ...]:
    """Return every suite under ``tests/scripts``, framework suites first.

    Only the extensions this host runs are taken. The rest keep the byte order
    ``LC_ALL=C sort`` gave them, so a run's order is the same on every host and
    does not depend on the locale.
    """
    tree = Tree(
        root=context.repo_root,
        environment=context.environment(),
        timeout=context.remaining(),
    )
    try:
        found = tree.files((_DIRECTORY,), names=_names(current_host()))
    except TreeError as error:
        raise RuntimeError(
            f"cannot discover the script test suites: {error}"
        ) from error
    ordered = sorted(found, key=lambda path: path.encode())
    priority = [
        path for name in _PRIORITY for path in ordered if Path(path).stem == name
    ]
    rest = [path for path in ordered if path not in priority]
    return tuple(context.repo_root / path for path in (*priority, *rest))


def _argv(suite: Path) -> tuple[str, ...]:
    """Return the command that runs ``suite``, chosen by its extension."""
    if suite.suffix == ".ps1":
        return ("pwsh", "-NoProfile", "-File", str(suite))
    return ("bash", str(suite))


def _run_suite(context: RunContext, suite: Path) -> str | None:
    """Run one suite, report it, and return why it failed or ``None``.

    The capture is written under the run's scratch directory so the tally
    checker reads the same bytes the report shows, which is what
    ``check_suite_tally`` did with its two temporary files.
    """
    capture = context.wave / f"suite-{suite.name}.out"
    completed = call(context, _argv(suite))
    text = completed.stdout + completed.stderr
    try:
        capture.write_text(text, encoding="utf-8")
    except OSError as error:
        report.print_step_error(
            context, f"cannot record the capture of {suite}: {error}"
        )
        return str(error)
    if not context.quiet or not completed.ok:
        report.print_raw(text)
    reason = tally.check(suite, capture, completed.returncode)
    if reason is None and not completed.ok:
        # WHY the exit status again: a suite that never enrolled in the tally
        # contract has only its exit status to judge, and the shell step returned
        # that status when the tally checker had no complaint.
        reason = f"exited with status {completed.returncode}"
    if reason is None:
        return None
    if context.quiet and completed.ok:
        report.print_raw(text)
    report.print_step_error(context, f"FAILED script tests: {suite.name} — {reason}")
    _indent(text)
    return reason


def _indent(text: str) -> None:
    """Show the capture's tail under a gutter, eliding the middle when it is long.

    The lines are the suite's own, so they go through the console's one
    encoding policy: a framework suite prints check marks and the capture
    decodes an undecodable byte as U+FFFD, and neither can be written back to
    a cp1252 console.
    """
    lines = text.splitlines()
    if len(lines) <= _FULL_LINES:
        shown = lines
    else:
        shown = [
            *lines[:_EDGE_LINES],
            "...",
            *lines[-_EDGE_LINES:],
        ]
    for line in shown:
        stream.forward_text(sys.stderr, f"  | {line}\n")


register_step(
    _NUMBER,
    _ID,
    _NAME,
    run,
    multiplier=_MULTIPLIER,
    tools=_tools(current_host()),
)
