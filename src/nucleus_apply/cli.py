"""The ``nucleus apply`` entry point: subcommands, flags, phases, and history.

Each phase lives in its own module; this entry point keeps the ordering, the
history record, and the exit status, which are the three things an operator and
`nucleus apply status` observe.
"""

import getpass
import os
import platform
import re
import shlex
import shutil
import signal
import sys
import time
import traceback
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from types import FrameType
from typing import NoReturn

from nucleus import Invocation
from nucleus.core import activation as core_activation
from nucleus.core import cli as core_cli
from nucleus.core import (
    frames,
    jsonio,
    output,
    platform_,
    platform_registry,
    post_activation,
    process,
    space,
    stream,
    sudo,
)
from nucleus.core.cli import (
    CommandSpec,
    Option,
    Parsed,
    Positional,
    Subcommand,
    UsageError,
)
from nucleus.core.identity import Identity
from nucleus.core.output import Level
from nucleus.core.progress import Progress
from nucleus_apply import (
    activation,
    console,
    diagnostics,
    env,
    gates,
    health,
    history,
    post_apply,
    preflight,
    prek,
    rebuild,
    runlog,
    stages,
    store,
)
from nucleus_apply.console import ApplyError
from nucleus_integrations.console import IntegrationError
from nucleus_macos import cli as macos_cli
from nucleus_macos import post_activation as macos_post_activation
from nucleus_nixos import post_activation as nixos_post_activation
from nucleus_svc import caddy_trust

"""Public API of this module."""
__all__ = ("COMMAND_SPEC", "STATUS_SUBCOMMAND", "main", "run_status")

"""The label every line this command writes carries."""
_COMMAND = "apply"

"""The exit code for a caller mistake, which retrying correctly can fix."""
_USAGE_EXIT = 2

"""The phase status line the pre-flight portion opens with."""
_PRE_APPLY_MESSAGE = "checking pre-flight prerequisites..."

"""The phase status line the apply portion opens with."""
_APPLY_MESSAGE = "switching host configuration..."

"""The phase status line the post-apply portion opens with."""
_POST_APPLY_MESSAGE = "syncing models, Jellyfin, VMs, and caches"

"""The status a SIGINT reports."""
_SIGINT_STATUS = 130

"""The status a SIGTERM reports."""
_SIGTERM_STATUS = 143

"""The shape of a valid nonnegative byte count."""
_NONNEGATIVE = re.compile(r"[0-9]+")

"""The ids of the apply stages, in the order a report lists them."""
_APPLY_PHASE_IDS = tuple(identity.id for identity in stages.APPLY_PHASES)

"""The maximum child lines the failure tail carries."""
_TAIL_LINES = 20

"""The maximum UTF-8 bytes the failure tail carries."""
_TAIL_BYTES = 4096

"""The host-to-platform registry that decides which job list a host runs."""
_HOST_PLATFORMS = Path("src") / "nucleus" / "config" / "host-platform-registry.json"

"""The job list and the package its step modules live in, by platform key."""
_JOBS: Mapping[str, tuple[str, tuple[post_activation.Job, ...]]] = {
    platform_.Host.MACOS.value: ("nucleus_macos", macos_post_activation.JOBS),
    platform_.Host.LINUX.value: ("nucleus_nixos", nixos_post_activation.JOBS),
}

"""The apply flags shared by the default form and the ``apply`` subcommand."""
_APPLY_OPTIONS = (
    Option(
        long="--no-ai-sync",
        short=None,
        dest="no_ai_sync",
        takes_value=False,
        help="Disable the post-apply model sync.",
    ),
    Option(
        long="--replica-sync",
        short=None,
        dest="replica_sync",
        takes_value=False,
        help="Run the post-apply replica sync now.",
    ),
    Option(
        long="--vm-setup",
        short=None,
        dest="vm_setup",
        takes_value=False,
        help="Provision the VMs fully in the post-apply.",
    ),
    Option(
        long="--no-vm-sync",
        short=None,
        dest="no_vm_sync",
        takes_value=False,
        help="Disable the post-apply VM config refresh.",
    ),
    Option(
        long="--no-health-check",
        short=None,
        dest="no_health_check",
        takes_value=False,
        help="Skip pre-apply and pre-build health checks.",
        platforms=("posix",),
    ),
    Option(
        long="--store-audit",
        short=None,
        dest="store_audit",
        takes_value=False,
        help="Run the Nix store baseline report during health checks.",
        platforms=("posix",),
    ),
    Option(
        long="--min-free-bytes",
        short=None,
        dest="min_free_bytes",
        takes_value=True,
        help=(
            "Forward the minimum free-bytes threshold to apply-time health "
            f"checks (default: {space.minimum(space.load())})."
        ),
        metavar="BYTES",
        value_type="bytes",
    ),
    Option(
        long="--user",
        short=None,
        dest="target_user",
        takes_value=True,
        help="Target this user for a standalone Home Manager rebuild.",
        metavar="NAME",
    ),
    Option(
        long="--verbose",
        short=None,
        dest="verbose",
        takes_value=True,
        repeatable=True,
        optional_value=True,
        help="Stream child lines live; --verbose alone selects all phases.",
        metavar="PHASE[,PHASE...]",
    ),
)

"""The health-check flags, shared by the standalone and apply forms."""
_HEALTH_OPTIONS = (
    replace(_APPLY_OPTIONS[6], platforms=("posix",)),
    replace(_APPLY_OPTIONS[8], platforms=("posix",)),
    Option(
        long="--secret-health",
        short=None,
        dest="secret_health",
        takes_value=False,
        help="Enable secret decryption checks.",
        platforms=("posix",),
    ),
    Option(
        long="--no-secret-health",
        short=None,
        dest="secret_health",
        takes_value=False,
        negates="secret_health",
        help="Disable secret decryption checks.",
        platforms=("posix",),
    ),
    Option(
        long="--log-health",
        short=None,
        dest="log_health",
        takes_value=False,
        help="Enable log health checks.",
        platforms=("posix",),
    ),
    Option(
        long="--store-audit",
        short=None,
        dest="store_audit",
        takes_value=False,
        help="Enable the Nix store baseline report.",
        platforms=("posix",),
    ),
    Option(
        long="--no-store-audit",
        short=None,
        dest="store_audit",
        takes_value=False,
        negates="store_audit",
        help="Disable the Nix store baseline report.",
        platforms=("posix",),
    ),
)

"""The implicit help option carried in the completion spec."""
_HELP_OPTION = Option(
    long="--help",
    short="-h",
    dest="help",
    takes_value=False,
    help="Show help.",
)

"""The status subcommand shared by the POSIX and Windows apply grammars."""
STATUS_SUBCOMMAND = Subcommand(
    name="status",
    summary="Show apply history (read-only).",
    handler="status",
    options=(
        Option(
            long="--history",
            short=None,
            dest="history",
            takes_value=True,
            help="Show the N newest records, most recent first.",
            metavar="N",
            value_type="count",
            platforms=("posix",),
        ),
        Option(
            long="--json",
            short=None,
            dest="json",
            takes_value=False,
            help="Emit JSON output.",
            platforms=("posix",),
        ),
    ),
)

"""The declarative grammar of ``nucleus apply``."""
COMMAND_SPEC = CommandSpec(
    name="apply",
    summary="Apply the Nix configuration for this host.",
    description=(
        "Apply the Nix configuration, record the outcome in the apply history, "
        "or inspect the health and history helpers."
    ),
    options=(*_APPLY_OPTIONS, _HELP_OPTION),
    subcommands=(
        Subcommand(
            name="apply",
            summary="Apply the Nix configuration (default).",
            handler="apply",
            options=_APPLY_OPTIONS,
        ),
        Subcommand(
            name="record",
            summary="Append one history record (used by the Windows apply).",
            handler="record",
            options=(
                Option(
                    long="--result",
                    short=None,
                    dest="result",
                    takes_value=True,
                    choices=("success", "failure"),
                    help="Record this result.",
                    metavar="RESULT",
                    platforms=("posix",),
                ),
                Option(
                    long="--phase",
                    short=None,
                    dest="phase",
                    takes_value=True,
                    help="Record the failing phase.",
                    metavar="NAME",
                    platforms=("posix",),
                ),
            ),
        ),
        STATUS_SUBCOMMAND,
        Subcommand(
            name="health-check",
            summary="Run pre-flight health checks.",
            handler="health-check",
            options=_HEALTH_OPTIONS,
        ),
        Subcommand(
            name="audit-store",
            summary="Report Nix store baseline.",
            handler="audit-store",
        ),
        Subcommand(
            name="diagnostics",
            summary="Collect the evidence for a failed apply.",
            handler="diagnostics",
            positionals=(
                Positional(
                    name="output-file",
                    help="Collect the evidence for a failed apply into this file.",
                    required=True,
                ),
                Positional(
                    name="failure-message-file",
                    help="Read the captured failure message from this file.",
                ),
            ),
        ),
        Subcommand(
            name="internal",
            summary="Run an internal activation hook.",
            handler="internal",
            hidden=True,
            passthrough=True,
        ),
    ),
    default_action="apply",
)


@dataclass(slots=True)
class _Options:
    """The apply flags, with the defaults."""

    ai_sync: bool = True
    replica_sync: bool = False
    vm_sync: bool = True
    vm_setup: bool = False
    store_audit: bool = False
    health_check: bool = True
    min_free_bytes: str = ""
    target_user: str = ""
    verbose: tuple[str, ...] = ()
    help: bool = False


@dataclass(slots=True)
class _RunState:
    """The run log and report shared by the failure boundary."""

    log: runlog.RunLog | None = None
    report: stream.Report | None = None
    stage: str = stages.PRE_APPLY.id
    history: _HistoryState | None = None


@dataclass(frozen=True, slots=True)
class _PostApplyOutcome:
    """What the post-apply phase recorded: its step outcome and any failure."""

    outcome: post_apply.PostApply
    failure: ApplyError | post_activation.PostActivationError | OSError | None


@dataclass(slots=True)
class _HistoryState:
    """The record endpoint: the phase in flight and whether a record exists."""

    root: Path
    host: str
    user: str
    phase: str = stages.PRE_APPLY.id
    recorded: bool = False
    report: stream.Report | None = None

    def record_success(self) -> None:
        """Record one successful apply, warning when the record cannot be written."""
        try:
            history.record(
                "success",
                "",
                self.root,
                self.host,
                self.user,
                report=self.report,
                stage=stages.POST_APPLY.id,
            )
        except history.HistoryError:
            console.warn(
                "failed to record apply success", label=stages.APPLY_HISTORY.name
            )
        self.recorded = True

    def record_failure(self) -> None:
        """Record one failed apply at the phase in flight, best effort.

        WHY nothing is reported: the run is already ending with the failure that
        matters, and a record that cannot be written must not replace it.
        """
        stage = self.phase if self.phase in _APPLY_PHASE_IDS else stages.POST_APPLY.id
        try:
            history.record(
                "failure",
                self.phase,
                self.root,
                self.host,
                self.user,
                report=self.report,
                stage=stage,
            )
        except history.HistoryError, OSError:
            return
        self.recorded = True


class _Interrupted(Exception):
    """A signal that ends the run with a conventional signal status."""

    def __init__(self, status: int) -> None:
        """Hold the status this interruption reports."""
        super().__init__(f"interrupted with status {status}")
        self.status = status


def main(invocation: Invocation) -> int:
    """Run ``nucleus apply`` and return its exit code, never raising for a caller mistake."""
    state = _RunState()
    try:
        try:
            parsed = core_cli.parse_invocation(
                COMMAND_SPEC, invocation, allow_hidden=True
            )
        except UsageError as error:
            return core_cli.fail_usage(COMMAND_SPEC, error)
        if parsed.help:
            return core_cli.write_help(COMMAND_SPEC, parsed.command)
        # WHY before the apply pre-flight: the evidence collector exists for a
        # failed apply, so it has to run in whatever context that failure left,
        # root included. It reads and writes one report file and changes nothing,
        # and the pre-flight's git assumptions do not hold there.
        if parsed.command == ("diagnostics",):
            if not core_cli.value(parsed, "output-file"):
                return core_cli.fail_usage(
                    COMMAND_SPEC,
                    UsageError(
                        "missing required argument 'output-file'",
                        core_cli.render_usage(COMMAND_SPEC, command=parsed.command),
                    ),
                )
            return diagnostics.run(parsed)
        if parsed.command == ("internal",):
            state.stage = "internal"
            return _internal(parsed.args)
        root = env.repository_root()
        os.environ["NUCLEUS_REPO_ROOT"] = str(root)
        preflight.ensure_live_checkout(
            root,
            core_cli.replay_arguments(COMMAND_SPEC, invocation, allow_hidden=True),
        )
        env.ensure_environment(root)
        wants_log = parsed.command in ((), ("apply",), ("health-check",))
        if not wants_log:
            return _dispatch(parsed)
        log = runlog.RunLog.create(root)
        state.log = log
        with log:
            try:
                return _dispatch(parsed, log=log, state=state)
            except _Interrupted as interruption:
                return interruption.status
            except Exception as error:  # noqa: BLE001 - top-level failure boundary
                return _report_failure(error, state)
    except _Interrupted as interruption:
        return interruption.status
    except Exception as error:  # noqa: BLE001 - pre-log failure boundary
        return _report_failure(error, state)


def _report_failure(error: Exception, state: _RunState) -> int:
    """Report one run failure once and return its exit status."""
    if isinstance(error, _Interrupted):
        return error.status
    if isinstance(error, process.CommandFailed):
        return _report_command_failure(error, state)
    if isinstance(error, ApplyError):
        if error.reported:
            _emit_log_hint(state)
            return error.code
        _failure_summary(str(error), state)
        return error.code
    if isinstance(error, (IntegrationError, core_activation.ActivationError)):
        _failure_summary(str(error), state)
        return 1
    if isinstance(error, OSError):
        _failure_summary(f"{type(error).__name__}: {error}", state)
        return 1
    if isinstance(error, Exception):
        if state.report is not None and state.report.shows(state.stage):
            _write_traceback(error)
        _failure_summary(f"{type(error).__name__}: {error}", state)
        return 1
    raise error


def _failure_summary(detail: str, state: _RunState) -> None:
    """Emit the final F1 error line naming the stage, detail, and run log."""
    phase = state.history.phase if state.history is not None else state.stage
    suffix = f", log: {state.log.path}" if state.log is not None else ""
    _write_error(f"{phase}: {detail}{suffix}")


def _report_command_failure(error: process.CommandFailed, state: _RunState) -> int:
    """Report a failed child with its operation, status, log, and hidden tail."""
    completed = error.completed
    operation = shlex.join(completed.argv)
    phase = state.history.phase if state.history is not None else state.stage
    suffix = f", log: {state.log.path}" if state.log is not None else ""
    _write_error(
        f"{phase}: {operation} failed with exit status {completed.returncode}{suffix}"
    )
    hidden = state.report is None or not state.report.shows(state.stage)
    if hidden and state.log is not None:
        tail = _bounded_tail(completed.stderr.strip() or completed.stdout.strip())
        if tail:
            paint = output.palette_for(sys.stderr, sys.stderr)
            for line in tail.split("\n"):
                rendered = output.format_stream_line(_COMMAND, line, paint) + "\n"
                state.log.console_only(rendered, stderr=True)
        _emit_log_hint(state, named=True)
    return 1


def _emit_log_hint(state: _RunState, *, named: bool = False) -> None:
    """Write the console-only log hint when this run owns a log."""
    if state.log is not None:
        hint = (
            f"{_COMMAND}: see the full log for details\n"
            if named
            else f"{_COMMAND}: see the full log: {state.log.path}\n"
        )
        state.log.console_only(hint, stderr=True)


def _bounded_tail(text: str) -> str:
    """Return the last bounded lines and bytes of ``text``."""
    lines = text.splitlines()[-_TAIL_LINES:]
    encoded = "\n".join(lines).encode("utf-8")
    if len(encoded) <= _TAIL_BYTES:
        return "\n".join(lines)
    return encoded[-_TAIL_BYTES:].decode("utf-8", errors="ignore")


def _write_traceback(error: Exception) -> None:
    """Write a prefixed traceback for an unexpected exception."""
    paint = output.palette_for(sys.stderr, sys.stderr)
    for line in traceback.format_exception(error):
        for part in line.rstrip("\n").splitlines():
            rendered = output.format_message(_COMMAND, part, paint=paint) + "\n"
            output.write_text(sys.stderr, rendered)


def _internal(arguments: Sequence[str]) -> int:
    """Run one hidden activation hook or macOS activation step."""
    if arguments[:1] == ("macos",):
        return macos_cli.main(arguments[1:])
    if len(arguments) != 2:
        console.error("internal requires <hook> <paths-json>")
    hook, document = arguments
    return activation.run(hook, Path(document), label=stages.ACTIVATION.name)


def _dispatch(
    parsed: Parsed,
    *,
    log: runlog.RunLog | None = None,
    state: _RunState | None = None,
) -> int:
    """Route the parsed command to its handler, defaulting to the apply flow."""
    match parsed.command:
        case () | ("apply",):
            return _apply(parsed, log=log, state=state)
        case ("health-check",):
            return _health_check(parsed, log=log, state=state)
        case ("audit-store",):
            return _audit_store()
        case ("record",):
            return _record(parsed)
        case ("status",):
            return _status(parsed)
        case _:
            return core_cli.fail_usage(
                COMMAND_SPEC,
                UsageError(
                    f"unknown command {' '.join(parsed.command)}",
                    core_cli.render_usage(COMMAND_SPEC, command=parsed.command),
                ),
            )


def _health_check(
    parsed: Parsed,
    *,
    log: runlog.RunLog | None = None,
    state: _RunState | None = None,
) -> int:
    """Run the standalone health check the apply pre-flight calls."""
    root = env.repository_root()
    options = _health_options(parsed)
    report = _report(stages.HEALTH_PHASES, options.verbose, log, parsed.command)
    if state is not None:
        state.report = report
        state.stage = stages.HEALTH.id
    preflight.ensure_not_root(report=report, stage=stages.HEALTH.id)
    default_min_free = space.minimum(space.load())
    session: sudo.SudoSession | None = None
    prefix: tuple[str, ...] = ()
    if (
        options.store_audit
        and platform.system() == "Darwin"
        and shutil.which("nix") is not None
    ):
        session = _sudo_session(report=report, stage=stages.HEALTH.id)
        prefix = session.prefix
    try:
        health.run(
            root,
            min_free_bytes=(
                int(options.min_free_bytes)
                if options.min_free_bytes != ""
                else default_min_free
            ),
            prefix=prefix,
            secret_health=options.secret_health,
            log_health=options.log_health,
            store_audit=options.store_audit,
            report=report,
            stage=stages.HEALTH.id,
        )
    finally:
        if session is not None:
            session.stop()
    return 0


def _audit_store(
    *, report: stream.Report | None = None, stage: str = stages.HEALTH.id
) -> int:
    """Report the Nix store baseline without touching anything."""
    root = env.repository_root()
    if platform.system() == "Darwin":
        session = _sudo_session(report=report, stage=stage)
        try:
            store.audit(root, prefix=session.prefix, report=report, stage=stage)
        finally:
            session.stop()
    else:
        store.audit(root, prefix=(), report=report, stage=stage)
    return 0


def _record(parsed: Parsed) -> int:
    """Append one history record for a caller that ran its own apply flow."""
    result_raw = parsed.values.get("result")
    if result_raw is None:
        console.error("--result must be success or failure")
    result = core_cli.value(parsed, "result")
    phase = core_cli.value(parsed, "phase") if "phase" in parsed.values else ""
    root = env.repository_root()
    try:
        history.record(result, phase, root, _host_name(), Path.home().name)
    except (history.HistoryError, OSError) as cause:
        console.error(f"could not record the apply result: {cause}", label=_COMMAND)
    return 0


def _host_name() -> str:
    """Return the host name the history records for this machine."""
    return platform_.host_name()


def run_status(parsed: Parsed) -> int:
    """Print the apply history for a parsed status invocation."""
    return _status(parsed)


def _status(parsed: Parsed) -> int:
    """Print the apply history, newest record first."""
    as_json = core_cli.flag(parsed, "json")
    requested = core_cli.value(parsed, "history") if "history" in parsed.values else ""
    # WHY emptiness means absent: `--history=` and `--history ''` fall back to
    # the newest record instead of failing the integer check.
    explicit = requested != ""
    if explicit and not requested.isdigit():
        _usage_error(
            "status: --history requires a non-negative integer", parsed.command
        )
    count = int(requested) if explicit else 1
    if as_json:
        sys.stdout.write(history.render_json(_newest(count)))
        return 0
    if not explicit:
        sys.stdout.write(history.latest_human())
        return 0
    sys.stdout.write(history.entries_human(count))
    return 0


def _newest(count: int) -> tuple[Mapping[str, jsonio.JSON], ...]:
    """Return the ``count`` newest records, most recent first, for the JSON view."""
    entries = history.read_entries()
    return tuple(reversed(entries[max(0, len(entries) - count) :]))


@dataclass(slots=True)
class _HealthOptions:
    """The health-check flags, with the defaults."""

    min_free_bytes: str = ""
    secret_health: bool = True
    log_health: bool = False
    store_audit: bool = False
    verbose: tuple[str, ...] = ()


def _apply(
    parsed: Parsed,
    *,
    log: runlog.RunLog | None = None,
    state: _RunState | None = None,
) -> int:
    """Run the host's phase order for the options ``parsed`` carries."""
    options = _apply_options(parsed)
    report = _report(stages.APPLY_PHASES, options.verbose, log, parsed.command)
    if state is not None:
        state.report = report
        state.stage = stages.PRE_APPLY.id
    preflight.ensure_not_root(report=report, stage=stages.PRE_APPLY.id)
    run = _HistoryState(
        root=env.repository_root(),
        host=env.host_name(),
        user=_login(),
        report=report,
    )
    if state is not None:
        state.history = run
    log_path = log.path if log is not None else None
    if log_path is not None:
        console.log_path(log_path, opening=True)
    started = time.monotonic()
    system = platform.system()
    match system:
        case "Darwin":
            status = _with_signals(
                run,
                lambda: _darwin(
                    run, options, report=report, stage=stages.PRE_APPLY.id, state=state
                ),
            )
        case "Linux":
            status = _with_signals(
                run,
                lambda: _linux(
                    run, options, report=report, stage=stages.PRE_APPLY.id, state=state
                ),
            )
        case _:
            console.error(f"unsupported OS '{system}'")
    elapsed = time.monotonic() - started
    if status == 0:
        if log_path is not None:
            console.log_path(log_path, opening=False)
        console.done(elapsed=elapsed, log=log_path)
    return status


def _report(
    stage_table: Sequence[Identity],
    selected: Sequence[str],
    log: runlog.RunLog | None,
    command: tuple[str, ...],
) -> stream.Report:
    """Build the command's report, turning an invalid stage selection into exit 2."""
    log_path = log.path if log is not None else None
    try:
        return stream.Report.for_command(
            tuple(identity.id for identity in stage_table),
            selected,
            log_path,
            stream_failure_tail=False,
        )
    except ValueError as error:
        names = ", ".join(identity.name for identity in stage_table)
        _usage_error(
            f"invalid --verbose value: {error}, valid phases: {names}",
            command,
        )


def _with_signals(
    run: _HistoryState,
    phases: Callable[[], None],
) -> int:
    """Run ``phases`` with the signal statuses and the failure record.

    The record is an exit trap: any run that ends without a success record
    leaves a failure behind, so an exception neither branch below names is
    recorded too instead of exiting untracked.
    """
    previous = {
        number: signal.signal(number, _raise_for(number))
        for number in (signal.SIGINT, signal.SIGTERM)
    }
    try:
        phases()
    except _Interrupted as interruption:
        return interruption.status
    finally:
        _finish(run)
        for number, handler in previous.items():
            signal.signal(number, handler)
    return 0


def _finish(run: _HistoryState) -> None:
    """Record the run's failure once when no success was recorded."""
    if not run.recorded:
        run.record_failure()


def _raise_for(number: int) -> Callable[[int, FrameType | None], None]:
    """Return a signal handler that ends the run with the trap's status."""
    status = _SIGINT_STATUS if number == signal.SIGINT else _SIGTERM_STATUS

    def handler(signum: int, frame: FrameType | None) -> None:
        """Abandon the run; the frame is part of the signal API and unused."""
        raise _Interrupted(status)

    return handler


def _set_stage(run: _HistoryState, state: _RunState | None, stage: str) -> None:
    """Set the history phase and the failure-report stage together."""
    run.phase = stage
    if state is not None:
        state.stage = stage


def _darwin(
    run: _HistoryState,
    options: _Options,
    *,
    report: stream.Report,
    stage: str,
    state: _RunState | None,
) -> None:
    """Run the nix-darwin order: keys, health, pre-build, pins, switch, repair, post-apply."""
    if options.target_user:
        console.say(
            "--user is ignored on Darwin system rebuilds, host-level "
            "configuration selects the Home Manager user"
        )
    session = _sudo_session(report=report, stage=stages.PRE_APPLY.id)
    started = False
    preflight_progress: Progress | None = None
    try:
        _set_stage(run, state, stages.PRE_APPLY.id)
        with frames.Phase(stages.PRE_APPLY, _PRE_APPLY_MESSAGE) as progress:
            preflight_progress = progress
            with frames.Step(stages.HOST_KEYS, progress):
                preflight.install_host_keys(
                    run.root,
                    prefix=session.prefix,
                    report=report,
                    stage=stages.PRE_APPLY.id,
                    progress=progress,
                )
            _pre_rebuild(
                run,
                options,
                prefix=session.prefix,
                report=report,
                stage=stages.PRE_APPLY.id,
                progress=progress,
            )
            with frames.Step(stages.LINUX_BUILDER, progress):
                started = preflight.linux_builder(
                    run.root,
                    report=report,
                    stage=stages.PRE_APPLY.id,
                    progress=progress,
                )
            with frames.Step(stages.REPO_ROOT, progress):
                rebuild.install_repo_root(
                    run.root,
                    run.host,
                    prefix=session.prefix,
                    report=report,
                    stage=stages.PRE_APPLY.id,
                    progress=progress,
                )
            cleared: tuple[str, ...] = ()
            with frames.Step(stages.SERVICE_GATES, progress):
                cleared = gates.clear(
                    run.root,
                    run.host,
                    report=report,
                    stage=stages.PRE_APPLY.id,
                    progress=progress,
                )
        _set_stage(run, state, stages.APPLY.id)
        with frames.Phase(stages.APPLY, _APPLY_MESSAGE) as progress:
            session.verify(stage=stages.APPLY.id)
            with frames.Step(stages.SWITCH, progress):
                rebuild.rebuild(
                    run.root,
                    as_root=True,
                    app="darwin-rebuild",
                    flake="MacBook",
                    prefix=session.prefix,
                    report=report,
                    stage=stages.APPLY.id,
                    progress=progress,
                )
            with frames.Step(stages.REPAIR_GATES, progress):
                gates.repair(
                    run.root,
                    run.host,
                    cleared,
                    prefix=session.prefix,
                    report=report,
                    stage=stages.APPLY.id,
                    progress=progress,
                )
        _set_stage(run, state, stages.POST_APPLY.id)
        with frames.Phase(stages.POST_APPLY, _POST_APPLY_MESSAGE) as progress:
            session.verify(stage=stages.POST_APPLY.id)
            result = _post_rebuild(
                run,
                options,
                "sudo",
                session.prefix,
                report=report,
                stage=stages.POST_APPLY.id,
                progress=progress,
            )
        _finish_apply(run, result, "MacBook", state=state)
    finally:
        if started:
            preflight.stop_linux_builder(
                run.root,
                report=report,
                stage=stages.PRE_APPLY.id,
                progress=preflight_progress,
            )
        session.stop()


def _linux(
    run: _HistoryState,
    options: _Options,
    *,
    report: stream.Report,
    stage: str,
    state: _RunState | None,
) -> None:
    """Run the NixOS order, or the standalone Home Manager order on plain Linux."""
    if _nixos():
        if options.target_user:
            console.say(
                "--user is ignored on NixOS system rebuilds, host-level "
                "configuration selects the Home Manager user"
            )
        session = _sudo_session(report=report, stage=stages.PRE_APPLY.id)
        try:
            _set_stage(run, state, stages.PRE_APPLY.id)
            with frames.Phase(stages.PRE_APPLY, _PRE_APPLY_MESSAGE) as progress:
                with frames.Step(stages.HOST_KEYS, progress):
                    preflight.install_host_keys(
                        run.root,
                        prefix=session.prefix,
                        report=report,
                        stage=stages.PRE_APPLY.id,
                        progress=progress,
                    )
                _pre_rebuild(
                    run,
                    options,
                    prefix=session.prefix,
                    report=report,
                    stage=stages.PRE_APPLY.id,
                    progress=progress,
                )
                with frames.Step(stages.REPO_ROOT, progress):
                    rebuild.install_repo_root(
                        run.root,
                        run.host,
                        prefix=session.prefix,
                        report=report,
                        stage=stages.PRE_APPLY.id,
                        progress=progress,
                    )
                cleared: tuple[str, ...] = ()
                with frames.Step(stages.SERVICE_GATES, progress):
                    cleared = gates.clear(
                        run.root,
                        run.host,
                        report=report,
                        stage=stages.PRE_APPLY.id,
                        progress=progress,
                    )
            _set_stage(run, state, stages.APPLY.id)
            with frames.Phase(stages.APPLY, _APPLY_MESSAGE) as progress:
                session.verify(stage=stages.APPLY.id)
                with frames.Step(stages.SWITCH, progress):
                    rebuild.rebuild(
                        run.root,
                        as_root=True,
                        app="nixos-rebuild",
                        flake="NixOS",
                        prefix=session.prefix,
                        report=report,
                        stage=stages.APPLY.id,
                        progress=progress,
                    )
                with frames.Step(stages.REPAIR_GATES, progress):
                    gates.repair(
                        run.root,
                        run.host,
                        cleared,
                        prefix=session.prefix,
                        report=report,
                        stage=stages.APPLY.id,
                        progress=progress,
                    )
            _set_stage(run, state, stages.POST_APPLY.id)
            with frames.Phase(stages.POST_APPLY, _POST_APPLY_MESSAGE) as progress:
                session.verify(stage=stages.POST_APPLY.id)
                result = _post_rebuild(
                    run,
                    options,
                    "sudo",
                    session.prefix,
                    report=report,
                    stage=stages.POST_APPLY.id,
                    progress=progress,
                )
            _finish_apply(run, result, "NixOS", state=state)
        finally:
            session.stop()
        return
    user = options.target_user or os.environ.get("NUCLEUS_USERNAME") or run.user
    session = _sudo_session(report=report, stage=stages.PRE_APPLY.id)
    try:
        _set_stage(run, state, stages.PRE_APPLY.id)
        with frames.Phase(stages.PRE_APPLY, _PRE_APPLY_MESSAGE) as progress:
            _pre_rebuild(
                run,
                options,
                prefix=session.prefix,
                report=report,
                stage=stages.PRE_APPLY.id,
                progress=progress,
            )
            with frames.Step(stages.REPO_ROOT, progress):
                rebuild.install_repo_root(
                    run.root,
                    run.host,
                    prefix=session.prefix,
                    report=report,
                    stage=stages.PRE_APPLY.id,
                    progress=progress,
                )
            cleared: tuple[str, ...] = ()
            with frames.Step(stages.SERVICE_GATES, progress):
                cleared = gates.clear(
                    run.root,
                    run.host,
                    report=report,
                    stage=stages.PRE_APPLY.id,
                    progress=progress,
                )
        _set_stage(run, state, stages.APPLY.id)
        with frames.Phase(stages.APPLY, _APPLY_MESSAGE) as progress:
            with frames.Step(stages.SWITCH, progress):
                rebuild.switch(
                    run.root,
                    as_root=False,
                    app="home-manager",
                    flake=user,
                    prefix=session.prefix,
                    report=report,
                    stage=stages.APPLY.id,
                    progress=progress,
                )
            with frames.Step(stages.REPAIR_GATES, progress):
                gates.repair(
                    run.root,
                    run.host,
                    cleared,
                    prefix=session.prefix,
                    report=report,
                    stage=stages.APPLY.id,
                    progress=progress,
                )
        _set_stage(run, state, stages.POST_APPLY.id)
        with frames.Phase(stages.POST_APPLY, _POST_APPLY_MESSAGE) as progress:
            session.verify(stage=stages.POST_APPLY.id)
            result = _post_rebuild(
                run,
                options,
                "user",
                session.prefix,
                report=report,
                stage=stages.POST_APPLY.id,
                progress=progress,
            )
        _finish_apply(run, result, "NixOS", state=state)
    finally:
        session.stop()


def _pre_rebuild(
    run: _HistoryState,
    options: _Options,
    *,
    prefix: tuple[str, ...],
    report: stream.Report,
    stage: str,
    progress: Progress | None = None,
) -> None:
    """Run the phases that precede the rebuild, in order."""
    with frames.Step(stages.HEALTH_CHECK, progress):
        rebuild.run_health_check(
            run.root,
            enabled=options.health_check,
            store_audit=options.store_audit,
            min_free_bytes=options.min_free_bytes,
            prefix=prefix,
            report=report,
            stage=stage,
            progress=progress,
        )
    with frames.Step(stages.PRE_BUILD, progress):
        rebuild.pre_build(
            run.root,
            run.host,
            options.target_user,
            prefix=prefix,
            report=report,
            stage=stage,
            progress=progress,
        )
    with frames.Step(stages.FLAKE_INPUTS, progress):
        rebuild.pin_flake_inputs(
            run.root, prefix=prefix, report=report, stage=stage, progress=progress
        )
    with frames.Step(stages.DEVSHELL, progress):
        rebuild.pin_devshell(
            run.root, prefix=prefix, report=report, stage=stage, progress=progress
        )


def _post_rebuild(
    run: _HistoryState,
    options: _Options,
    trust: str,
    prefix: tuple[str, ...],
    *,
    report: stream.Report,
    stage: str,
    progress: Progress | None = None,
) -> _PostApplyOutcome:
    """Run the phases that follow the rebuild and return the post-apply outcome."""
    failed_post_rebuild: (
        post_activation.PostActivationError | OSError | ApplyError | None
    ) = None
    try:
        with frames.Step(stages.POST_ACTIVATION, progress):
            package, jobs = _jobs_for(run.root, run.host)
            post_activation.run(
                jobs,
                package=package,
                report=report,
                stage=stage,
                progress=progress,
            )
    except (ApplyError, post_activation.PostActivationError, OSError) as error:
        # WHY caught and continued: one failed job, or a job list the registry
        # cannot supply, must not skip the hooks, the CA trust or the post-apply
        # tail, so the failure is recorded here and the run still fails once those
        # phases have run. WHY ``OSError`` too: a job the runner cannot even spawn
        # reports that way, and the phases after it are owed to a failed job just
        # the same.
        failed_post_rebuild = error
        run.record_failure()
    with frames.Step(stages.GIT_HOOKS, progress):
        _prek_hooks(run.root, report=report, stage=stage, progress=progress)
    with frames.Step(stages.CADDY, progress):
        # WHY no status check: the step writes its own failure line, and apply
        # succeeds without local CA trust.
        caddy_trust.run(
            (trust,),
            sudo_prefix=prefix,
            report=report,
            stage=stage,
            progress=progress,
        )
    outcome = post_apply.run(
        run.root,
        ai_sync=options.ai_sync,
        replica_sync=options.replica_sync,
        vm_sync=options.vm_sync,
        vm_setup=options.vm_setup,
        sudo_prefix=prefix,
        report=report,
        stage=stage,
        progress=progress,
    )
    return _PostApplyOutcome(outcome, failed_post_rebuild)


def _finish_apply(
    run: _HistoryState,
    result: _PostApplyOutcome,
    manual_host: str,
    *,
    state: _RunState | None,
) -> None:
    """Run the manual phase, then raise the recorded failure or record success."""
    _set_stage(run, state, stages.MANUAL.id)
    manual_failure: Exception | None = None
    try:
        with (
            frames.Phase(stages.MANUAL, post_apply.MANUAL_MESSAGE) as progress,
            frames.Step(stages.MANUAL_STEPS, progress),
        ):
            post_apply.manual(run.root, manual_host)
    except _Interrupted:
        raise
    except Exception as error:  # noqa: BLE001 - the post-apply failure wins
        manual_failure = error
    finally:
        # WHY only a failed post-apply restores its stage: it owns the record and
        # the summary, while a manual-only failure stays attributed to manual.
        if not result.outcome.ok or result.failure is not None:
            _set_stage(run, state, stages.POST_APPLY.id)
    if not result.outcome.ok:
        failed = ", ".join(identity.name for identity in result.outcome.failed)
        raise ApplyError(f"failed at {failed}", 1)
    if result.failure is not None:
        # WHY the error's own text: it already names every failed job or the registry
        # that could not supply them, so the run reports it rather than a second text.
        raise ApplyError(str(result.failure), 1)
    if manual_failure is not None:
        raise manual_failure
    run.record_success()


def _jobs_for(root: Path, host: str) -> tuple[str, tuple[post_activation.Job, ...]]:
    """Return the package and job tuple of the platform ``host`` runs on.

    Raises:
        ApplyError: When the registry names no platform for ``host`` or that
            platform has no list here, because running another host's jobs would
            write that host's settings.
    """
    registry = root / _HOST_PLATFORMS
    try:
        platform = platform_registry.platform_for_host(registry, host)
    except OSError as error:
        raise ApplyError(f"cannot read {registry}, {error}") from error
    except (platform_registry.RegistryError, ValueError) as error:
        raise ApplyError(str(error)) from error
    selection = _JOBS.get(platform)
    if selection is None:
        raise ApplyError(f"no post-activation job list for platform '{platform}'")
    return selection


def _prek_hooks(
    root: Path,
    *,
    report: stream.Report,
    stage: str,
    progress: Progress | None = None,
) -> None:
    """Install the prek hooks the rebuild's activation expects."""
    prek.install_hooks(root, report=report, stage=stage, progress=progress)


def _sudo_session(
    *,
    report: stream.Report | None = None,
    stage: str = stages.PRE_APPLY.id,
) -> sudo.SudoSession:
    """Start the apply's one sudo session, reporting authentication failure."""
    try:
        return sudo.SudoSession().start(report=report, stage=stage)
    except sudo.SudoAuthError as cause:
        console.error(str(cause))


def _nixos() -> bool:
    """Return whether this Linux host carries a NixOS system."""
    return Path("/etc/NIXOS").is_file()


def _login() -> str:
    """Return the invoking user's login name, as ``id -un`` reports it."""
    return getpass.getuser()


def _min_free_error(command: tuple[str, ...]) -> NoReturn:
    """Report an invalid ``--min-free-bytes`` value as a usage error."""
    _usage_error(
        "--min-free-bytes requires a nonnegative integer value in bytes",
        command,
    )


def _parse_min_free_bytes(value: str, command: tuple[str, ...]) -> str:
    """Validate a nonnegative byte count that fits the host integer range."""
    if _NONNEGATIVE.fullmatch(value) is None:
        _min_free_error(command)
    digits = value.lstrip("0") or "0"
    limit = str(sys.maxsize)
    if len(digits) > len(limit) or (len(digits) == len(limit) and digits > limit):
        _min_free_error(command)
    return digits


def _verbose_values(parsed: Parsed, stage_table: Sequence[Identity]) -> tuple[str, ...]:
    """Return the selected verbose stage ids from the parsed option value."""
    raw = parsed.values.get("verbose")
    if raw is None:
        return ()
    if raw is True:
        return tuple(identity.id for identity in stage_table)
    if isinstance(raw, str):
        return tuple(raw.split(","))
    if isinstance(raw, tuple):
        tokens: list[str] = []
        for item in raw:
            tokens.extend(item.split(","))
        return tuple(tokens)
    raise TypeError("verbose is not a repeatable string option")


def _apply_options(parsed: Parsed) -> _Options:
    """Return the apply options ``parsed`` carries."""
    min_free = (
        _parse_min_free_bytes(core_cli.value(parsed, "min_free_bytes"), parsed.command)
        if "min_free_bytes" in parsed.values
        else ""
    )
    target_user = (
        core_cli.value(parsed, "target_user") if "target_user" in parsed.values else ""
    )
    if "target_user" in parsed.values and not target_user:
        _usage_error("--user requires a non-empty value", parsed.command)
    store_audit = core_cli.flag(parsed, "store_audit")
    return _Options(
        ai_sync=not core_cli.flag(parsed, "no_ai_sync"),
        replica_sync=core_cli.flag(parsed, "replica_sync"),
        vm_sync=not core_cli.flag(parsed, "no_vm_sync"),
        vm_setup=core_cli.flag(parsed, "vm_setup"),
        store_audit=store_audit,
        health_check=not core_cli.flag(parsed, "no_health_check"),
        min_free_bytes=min_free,
        target_user=target_user,
        verbose=_verbose_values(parsed, stages.APPLY_PHASES),
    )


def _health_options(parsed: Parsed) -> _HealthOptions:
    """Return the health-check options ``parsed`` carries."""
    min_free = (
        _parse_min_free_bytes(core_cli.value(parsed, "min_free_bytes"), parsed.command)
        if "min_free_bytes" in parsed.values
        else ""
    )
    secret_health = parsed.values.get("secret_health")
    if secret_health is None:
        secret_health = True
    elif not isinstance(secret_health, bool):
        raise TypeError("secret_health is not a boolean flag")
    return _HealthOptions(
        min_free_bytes=min_free,
        secret_health=secret_health,
        log_health=core_cli.flag(parsed, "log_health"),
        store_audit=core_cli.flag(parsed, "store_audit"),
        verbose=_verbose_values(parsed, stages.HEALTH_PHASES),
    )


def _parse_apply(arguments: Sequence[str]) -> _Options:
    """Parse apply arguments with the shared grammar and report a caller mistake."""
    parsed = core_cli.parse(COMMAND_SPEC, arguments, allow_hidden=True)
    if parsed.help:
        return _Options(help=True)
    return _apply_options(parsed)


def _usage_error(message: str, command: tuple[str, ...] | None = None) -> NoReturn:
    """Report a caller mistake with exit 2, a usage error line, and the usage text."""
    _write_error(message)
    sys.stderr.write(core_cli.render_usage(COMMAND_SPEC, command=command or ()) + "\n")
    sys.stderr.flush()
    raise ApplyError(message, _USAGE_EXIT, reported=True)


def _write_error(message: str) -> None:
    """Write one ``error`` line under this command's label."""
    output.emit(
        _COMMAND,
        message,
        level=Level.ERROR,
        palette=output.palette(),
        stdout=sys.stdout,
        stderr=sys.stderr,
    )


def _report_unwritten(error: ApplyError) -> None:
    """Report ``error`` unless its line is already on stderr."""
    if not error.reported and str(error):
        _write_error(str(error))
