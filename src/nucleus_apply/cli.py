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
import signal
import sys
import traceback
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from types import FrameType
from typing import NoReturn

from nucleus import Invocation
from nucleus.core import activation as core_activation
from nucleus.core import jsonio, output, platform_, process, space, stream, sudo
from nucleus.core.output import Level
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
    store,
    terminal,
)
from nucleus_apply.console import ApplyError
from nucleus_integrations.console import IntegrationError
from nucleus_macos import cli as macos_cli
from nucleus_svc import caddy_trust

"""Public API of this module."""
__all__ = ("main",)

"""The label every line this command writes carries."""
_COMMAND = "apply"

"""The usage text ``nucleus apply --help`` prints."""
_USAGE = (
    Path(__file__)
    .with_name("usage.txt")
    .read_text(encoding="utf-8")
    .replace("{min_free_bytes}", str(space.minimum(space.load())))
)

"""The subcommands that shift their name before their own flag parse."""
_SUBCOMMANDS = ("health-check", "audit-store", "record", "status")

"""The exit code for a caller mistake, which retrying correctly can fix."""
_USAGE_EXIT = 2

"""The phase announcement the pre-flight portion opens with."""
_PREFLIGHT_MESSAGE = "checking pre-flight prerequisites..."

"""The phase announcement the rebuild portion opens with."""
_REBUILD_MESSAGE = "switching host configuration..."

"""The phase announcement the post-apply portion opens with."""
_POST_APPLY_MESSAGE = "running post-apply steps..."

"""The status a SIGINT reports."""
_SIGINT_STATUS = 130

"""The status a SIGTERM reports."""
_SIGTERM_STATUS = 143

"""The shape of a valid nonnegative byte count."""
_NONNEGATIVE = re.compile(r"[0-9]+")

"""The verbose stages an apply run selects between."""
_APPLY_STAGES = ("preflight", "rebuild", "post-apply")

"""The verbose stages a standalone health check selects between."""
_HEALTH_STAGES = ("health",)

"""The maximum child lines the failure tail carries."""
_TAIL_LINES = 20

"""The maximum UTF-8 bytes the failure tail carries."""
_TAIL_BYTES = 4096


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
    username: str = ""
    verbose: tuple[str, ...] = ()
    help: bool = False


@dataclass(slots=True)
class _RunState:
    """The run log and report shared by the failure boundary."""

    log: runlog.RunLog | None = None
    report: stream.Report | None = None
    stage: str = "preflight"
    history: _HistoryState | None = None


@dataclass(slots=True)
class _HistoryState:
    """The record endpoint: the phase in flight and whether a record exists."""

    root: Path
    host: str
    user: str
    phase: str = "preflight"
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
                stage="post-apply",
            )
        except history.HistoryError:
            console.warn("failed to record apply success", label="apply-history")
        self.recorded = True

    def record_failure(self) -> None:
        """Record one failed apply at the phase in flight, best effort.

        WHY nothing is reported: the run is already ending with the failure that
        matters, and a record that cannot be written must not replace it.
        """
        stage = self.phase if self.phase in _APPLY_STAGES else "post-apply"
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
        # WHY before the apply pre-flight: the evidence collector exists for a
        # failed apply, so it has to run in whatever context that failure left,
        # root included. It reads and writes one report file and changes nothing,
        # and the pre-flight's git assumptions do not hold there.
        if invocation.args[:1] == ("diagnostics",):
            return diagnostics.run(invocation.args[1:])
        if invocation.args[:1] == ("internal",):
            state.stage = "internal"
            return _internal(invocation.args[1:])
        root = env.repository_root()
        os.environ["NUCLEUS_REPO_ROOT"] = str(root)
        preflight.ensure_live_checkout(root, invocation.args)
        env.ensure_environment(root)
        action = invocation.args[0] if invocation.args else "apply"
        wants_log = action == "health-check" or action not in _SUBCOMMANDS
        help_requested = "-h" in invocation.args or "--help" in invocation.args
        if not wants_log or help_requested:
            return _dispatch(invocation)
        log = runlog.RunLog.create(root)
        state.log = log
        with log:
            try:
                return _dispatch(invocation, log=log, state=state)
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
    suffix = f"; log: {state.log.path}" if state.log is not None else ""
    _write_error(f"{phase}: {detail}{suffix}")


def _report_command_failure(error: process.CommandFailed, state: _RunState) -> int:
    """Report a failed child with its operation, status, log, and hidden tail."""
    completed = error.completed
    operation = shlex.join(completed.argv)
    message = str(error)
    phase = state.history.phase if state.history is not None else state.stage
    suffix = f"; log: {state.log.path}" if state.log is not None else ""
    _write_error(
        f"{phase}: {operation} failed with exit status "
        f"{completed.returncode}: {message}{suffix}"
    )
    hidden = state.report is None or not state.report.shows(state.stage)
    if hidden and state.log is not None:
        tail = _bounded_tail(completed.stderr.strip() or completed.stdout.strip())
        if tail:
            paint = output.palette_for(sys.stderr, sys.stderr)
            for line in tail.split("\n"):
                rendered = output.format_stream_line(_COMMAND, line, paint) + "\n"
                state.log.console_only(rendered, stderr=True)
        state.log.console_only(
            f"{_COMMAND}: see the full log: {state.log.path}\n", stderr=True
        )
    return 1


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
            sys.stderr.write(rendered)
    sys.stderr.flush()


def _internal(arguments: Sequence[str]) -> int:
    """Run one hidden activation hook or macOS activation step."""
    if arguments[:1] == ("macos",):
        return macos_cli.main(arguments[1:])
    if len(arguments) != 2:
        console.error("internal requires <hook> <paths-json>")
    hook, document = arguments
    return activation.run(hook, Path(document), label="activation")


def _dispatch(
    invocation: Invocation,
    *,
    log: runlog.RunLog | None = None,
    state: _RunState | None = None,
) -> int:
    """Route the first argument to its subcommand, defaulting to the apply flow."""
    arguments = invocation.args
    action = arguments[0] if arguments else "apply"
    if action in _SUBCOMMANDS:
        rest = arguments[1:]
        match action:
            case "health-check":
                return _health_check(rest, log=log, state=state)
            case "audit-store":
                return _audit_store()
            case "record":
                return _record(rest)
            case _:
                return _status(rest)
    return _apply(arguments, log=log, state=state)


def _health_check(
    arguments: Sequence[str],
    *,
    log: runlog.RunLog | None = None,
    state: _RunState | None = None,
) -> int:
    """Run the standalone health check the apply pre-flight calls."""
    root = env.repository_root()
    options = _HealthOptions()
    verbose: list[str] = []
    index = 0
    while index < len(arguments):
        token = arguments[index]
        match token:
            case "-h" | "--help":
                _usage()
                return 0
            case "--min-free-bytes":
                if index + 1 >= len(arguments):
                    _min_free_error()
                index += 1
                options.min_free_bytes = _parse_min_free_bytes(arguments[index])
            case _ if token.startswith("--min-free-bytes="):
                options.min_free_bytes = _parse_min_free_bytes(
                    token.removeprefix("--min-free-bytes=")
                )
            case "--secret-health":
                options.secret_health = True
            case "--no-secret-health":
                options.secret_health = False
            case "--log-health":
                options.log_health = True
            case "--store-audit":
                options.store_audit = True
            case "--no-store-audit":
                options.store_audit = False
            case "--verbose":
                verbose.extend(_HEALTH_STAGES)
            case _ if token.startswith("--verbose="):
                verbose.extend(_verbose_tokens(token.removeprefix("--verbose=")))
            case _:
                _usage_error(f"unsupported argument '{token}'")
        index += 1
    report = _report(_HEALTH_STAGES, tuple(verbose), log)
    if state is not None:
        state.report = report
        state.stage = "health"
    preflight.ensure_not_root(report=report, stage="health")
    default_min_free = space.minimum(space.load())
    health.run(
        root,
        min_free_bytes=(
            int(options.min_free_bytes)
            if options.min_free_bytes != ""
            else default_min_free
        ),
        secret_health=options.secret_health,
        log_health=options.log_health,
        store_audit=options.store_audit,
        report=report,
        stage="health",
    )
    console.done()
    return 0


def _audit_store(*, report: stream.Report | None = None, stage: str = "health") -> int:
    """Report the Nix store baseline without touching anything."""
    root = env.repository_root()
    if platform.system() == "Darwin":
        session = _sudo_session(report=report, stage=stage)
        try:
            store.audit(root, sudo_prefix=session.prefix, report=report, stage=stage)
        finally:
            session.stop()
    else:
        store.audit(root, sudo_prefix=(), report=report, stage=stage)
    console.done()
    return 0


def _record(arguments: Sequence[str]) -> int:
    """Append one history record for a caller that ran its own apply flow."""
    result = ""
    phase = ""
    index = 0
    while index < len(arguments):
        token = arguments[index]
        match token:
            case "--result":
                if index + 1 >= len(arguments):
                    console.error("--result requires a value")
                index += 1
                result = arguments[index]
            case "--phase":
                if index + 1 >= len(arguments):
                    console.error("--phase requires a value")
                index += 1
                phase = arguments[index]
            case _:
                console.error(f"unknown record option: {token}")
        index += 1
    if result not in {"success", "failure"}:
        console.error("--result must be success or failure")
    root = env.repository_root()
    try:
        history.record(result, phase, root, _host_name(), Path.home().name)
    except (history.HistoryError, OSError) as cause:
        console.error(f"could not record the apply result: {cause}", label=_COMMAND)
    return 0


def _host_name() -> str:
    """Return the host name the history records for this machine."""
    return platform_.host_name()


def _status(arguments: Sequence[str]) -> int:
    """Print the apply history, newest record first."""
    as_json = False
    requested = ""
    index = 0
    while index < len(arguments):
        token = arguments[index]
        match token:
            case "-h" | "--help":
                _usage()
                return 0
            case "--json":
                as_json = True
            case "--history":
                if index + 1 >= len(arguments):
                    console.error("status: --history requires a value")
                index += 1
                requested = arguments[index]
            case _ if token.startswith("--history="):
                requested = token.removeprefix("--history=")
            case _:
                console.error(f"status: unsupported argument '{token}'")
        index += 1
    # WHY emptiness means absent: `--history=` and `--history ''` fall back to
    # the newest record instead of failing the integer check.
    explicit = requested != ""
    if explicit and not requested.isdigit():
        console.error("status: --history requires a non-negative integer")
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


def _apply(
    arguments: Sequence[str],
    *,
    log: runlog.RunLog | None = None,
    state: _RunState | None = None,
) -> int:
    """Parse the apply flags, then run the host's phase order."""
    options = _parse_apply(arguments)
    if options.help:
        _usage()
        return 0
    if options.username:
        os.environ["NUCLEUS_USERNAME"] = options.username
    report = _report(_APPLY_STAGES, options.verbose, log)
    if state is not None:
        state.report = report
        state.stage = "preflight"
    preflight.ensure_not_root(report=report, stage="preflight")
    run = _HistoryState(
        root=env.repository_root(),
        host=env.host_name(),
        user=_login(),
        report=report,
    )
    if state is not None:
        state.history = run
    system = platform.system()
    match system:
        case "Darwin":
            return _with_signals(
                run,
                lambda: _darwin(
                    run, options, report=report, stage="preflight", state=state
                ),
            )
        case "Linux":
            return _with_signals(
                run,
                lambda: _linux(
                    run, options, report=report, stage="preflight", state=state
                ),
            )
        case _:
            console.error(f"unsupported OS '{system}'")


def _report(
    stages: Sequence[str],
    selected: Sequence[str],
    log: runlog.RunLog | None,
) -> stream.Report:
    """Build the command's report, turning an invalid stage selection into exit 2."""
    log_path = log.path if log is not None else None
    try:
        return stream.Report.for_command(
            stages, selected, log_path, stream_failure_tail=False
        )
    except ValueError as error:
        _usage_error(
            f"invalid --verbose value: {error}; valid stages: {', '.join(stages)}"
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
    """Run the nix-darwin order: keys, health, pre-build, pins, rebuild, post-apply."""
    if options.target_user:
        console.say(
            "--user is ignored on Darwin system rebuilds (host-level "
            "configuration selects the Home Manager user)."
        )
    session = _sudo_session(report=report, stage="preflight")
    started = False
    try:
        _set_stage(run, state, "preflight")
        console.say(_PREFLIGHT_MESSAGE, label="preflight")
        preflight.install_host_keys(run.root, report=report, stage="preflight")
        _pre_rebuild(run, options, report=report, stage="preflight")
        started = preflight.linux_builder(run.root, report=report, stage="preflight")
        rebuild.install_repo_root(run.root, run.host, report=report, stage="preflight")
        cleared = gates.clear(run.root, run.host, report=report, stage="preflight")
        _set_stage(run, state, "rebuild")
        console.say(_REBUILD_MESSAGE, label="rebuild")
        session.verify(stage="rebuild")
        rebuild.rebuild(
            run.root,
            as_root=True,
            app="darwin-rebuild",
            flake="MacBook",
            report=report,
            stage="rebuild",
        )
        gates.repair(run.root, run.host, cleared, report=report, stage="rebuild")
        _set_stage(run, state, "post-apply")
        console.say(_POST_APPLY_MESSAGE, label="post-apply")
        session.verify(stage="post-apply")
        _post_rebuild(
            run,
            options,
            "sudo",
            "MacBook",
            session.prefix,
            report=report,
            stage="post-apply",
            state=state,
        )
    finally:
        if started:
            preflight.stop_linux_builder(run.root, report=report, stage="preflight")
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
                "--user is ignored on NixOS system rebuilds (host-level "
                "configuration selects the Home Manager user)."
            )
        session = _sudo_session(report=report, stage="preflight")
        try:
            _set_stage(run, state, "preflight")
            console.say(_PREFLIGHT_MESSAGE, label="preflight")
            preflight.install_host_keys(run.root, report=report, stage="preflight")
            _pre_rebuild(run, options, report=report, stage="preflight")
            rebuild.install_repo_root(
                run.root, run.host, report=report, stage="preflight"
            )
            cleared = gates.clear(run.root, run.host, report=report, stage="preflight")
            _set_stage(run, state, "rebuild")
            console.say(_REBUILD_MESSAGE, label="rebuild")
            session.verify(stage="rebuild")
            rebuild.rebuild(
                run.root,
                as_root=True,
                app="nixos-rebuild",
                flake="NixOS",
                report=report,
                stage="rebuild",
            )
            gates.repair(run.root, run.host, cleared, report=report, stage="rebuild")
            _set_stage(run, state, "post-apply")
            console.say(_POST_APPLY_MESSAGE, label="post-apply")
            session.verify(stage="post-apply")
            _post_rebuild(
                run,
                options,
                "sudo",
                "NixOS",
                session.prefix,
                report=report,
                stage="post-apply",
                state=state,
            )
        finally:
            session.stop()
        return
    user = options.target_user or os.environ.get("NUCLEUS_USERNAME") or run.user
    session = _sudo_session(report=report, stage="preflight")
    try:
        _set_stage(run, state, "preflight")
        console.say(_PREFLIGHT_MESSAGE, label="preflight")
        _pre_rebuild(run, options, report=report, stage="preflight")
        cleared = gates.clear(run.root, run.host, report=report, stage="preflight")
        _set_stage(run, state, "rebuild")
        console.say(_REBUILD_MESSAGE, label="rebuild")
        rebuild.switch(
            run.root,
            as_root=False,
            app="home-manager",
            flake=user,
            report=report,
            stage="rebuild",
        )
        gates.repair(run.root, run.host, cleared, report=report, stage="rebuild")
        _set_stage(run, state, "post-apply")
        console.say(_POST_APPLY_MESSAGE, label="post-apply")
        session.verify(stage="post-apply")
        _post_rebuild(
            run,
            options,
            "user",
            "NixOS",
            session.prefix,
            report=report,
            stage="post-apply",
            state=state,
        )
    finally:
        session.stop()


def _pre_rebuild(
    run: _HistoryState,
    options: _Options,
    *,
    report: stream.Report,
    stage: str,
) -> None:
    """Run the phases that precede the rebuild, in order."""
    rebuild.run_health_check(
        run.root,
        enabled=options.health_check,
        store_audit=options.store_audit,
        min_free_bytes=options.min_free_bytes,
        report=report,
        stage=stage,
    )
    rebuild.pre_build(
        run.root, run.host, options.target_user, report=report, stage=stage
    )
    rebuild.pin_flake_inputs(run.root, report=report, stage=stage)
    rebuild.pin_devshell(run.root, report=report, stage=stage)


def _post_rebuild(
    run: _HistoryState,
    options: _Options,
    trust: str,
    manual_host: str,
    sudo_prefix: tuple[str, ...],
    *,
    report: stream.Report,
    stage: str,
    state: _RunState | None,
) -> None:
    """Run the phases that follow the rebuild, ending with the success record."""
    rebuild.install_repo_root(run.root, run.host, report=report, stage=stage)
    terminal.run(env.user_root(), report=report, stage=stage)
    _prek_hooks(run.root, report=report, stage=stage)
    _caddy_trust(trust, sudo_prefix, report=report, stage=stage)
    outcome = post_apply.run(
        run.root,
        ai_sync=options.ai_sync,
        replica_sync=options.replica_sync,
        vm_sync=options.vm_sync,
        vm_setup=options.vm_setup,
        manual_host=manual_host,
        report=report,
        stage=stage,
    )
    if not outcome.ok:
        run.phase = f"post-apply:{','.join(outcome.failed)}"
        raise ApplyError(f"post-apply steps failed: {', '.join(outcome.failed)}", 1)
    run.record_success()


def _prek_hooks(root: Path, *, report: stream.Report, stage: str) -> None:
    """Install the prek hooks the rebuild's activation expects."""
    prek.install_hooks(root, report=report, stage=stage)


def _caddy_trust(
    mode: str,
    sudo_prefix: tuple[str, ...],
    *,
    report: stream.Report | None = None,
    stage: str = "post-apply",
) -> None:
    """Trust the local CA, warning rather than failing when it does not take."""
    if (
        caddy_trust.run((mode,), sudo_prefix=sudo_prefix, report=report, stage=stage)
        != 0
    ):
        # WHY a warning: apply succeeds without local CA trust.
        console.warn(
            "local CA trust did not take (continuing without failing apply)",
            label="caddy-trust",
        )


def _sudo_session(
    *,
    report: stream.Report | None = None,
    stage: str = "preflight",
) -> sudo.SudoSession:
    """Start the apply's one sudo session, reporting authentication failure."""
    try:
        return sudo.SudoSession(interactive=sudo.is_interactive()).start(
            report=report, stage=stage
        )
    except sudo.SudoAuthError as cause:
        console.error(str(cause))


def _nixos() -> bool:
    """Return whether this Linux host carries a NixOS system."""
    return Path("/etc/NIXOS").is_file()


def _login() -> str:
    """Return the invoking user's login name, as ``id -un`` reports it."""
    return getpass.getuser()


def _min_free_error() -> NoReturn:
    """Report an invalid ``--min-free-bytes`` value as a usage error."""
    console.error(
        "--min-free-bytes requires a nonnegative integer value in bytes",
        code=_USAGE_EXIT,
    )


def _parse_min_free_bytes(value: str) -> str:
    """Validate a nonnegative byte count that fits the host integer range."""
    if _NONNEGATIVE.fullmatch(value) is None:
        _min_free_error()
    digits = value.lstrip("0") or "0"
    limit = str(sys.maxsize)
    if len(digits) > len(limit) or (len(digits) == len(limit) and digits > limit):
        _min_free_error()
    return digits


def _parse_apply(arguments: Sequence[str]) -> _Options:
    """Return the apply flags ``arguments`` carries, reporting an unknown one."""
    options = _Options()
    if os.environ.get("NUCLEUS_HEALTH_CHECK_STORE_AUDIT") == "1":
        options.store_audit = True
    verbose: list[str] = []
    index = 0
    while index < len(arguments):
        token = arguments[index]
        match token:
            case "-h" | "--help":
                options.help = True
            case "--no-ai-sync":
                options.ai_sync = False
            case "--replica-sync":
                options.replica_sync = True
            case "--no-vm-sync":
                options.vm_sync = False
            case "--vm-setup":
                options.vm_setup = True
            case "--store-audit":
                options.store_audit = True
            case "--no-health-check":
                options.health_check = False
            case "--min-free-bytes":
                if index + 1 >= len(arguments):
                    _min_free_error()
                index += 1
                options.min_free_bytes = _parse_min_free_bytes(arguments[index])
            case _ if token.startswith("--min-free-bytes="):
                options.min_free_bytes = _parse_min_free_bytes(
                    token.removeprefix("--min-free-bytes=")
                )
            case "--user":
                value = _next(arguments, index, token)
                index += 1
                if not value:
                    _usage_error("--user requires a non-empty value")
                options.target_user = value
            case _ if token.startswith("--user="):
                value = token.removeprefix("--user=")
                if not value:
                    _usage_error("--user requires a non-empty value")
                options.target_user = value
            case "--verbose":
                verbose.extend(_APPLY_STAGES)
            case _ if token.startswith("--verbose="):
                verbose.extend(_verbose_tokens(token.removeprefix("--verbose=")))
            case _:
                _usage_error(f"unsupported argument '{token}'")
        index += 1
    options.verbose = tuple(verbose)
    return options


def _verbose_tokens(value: str) -> tuple[str, ...]:
    """Split one comma-separated ``--verbose`` value, keeping empty tokens."""
    return tuple(value.split(","))


def _usage_error(message: str) -> NoReturn:
    """Report a caller mistake with exit 2, a usage error line, and the usage text."""
    _write_error(message)
    sys.stderr.write(_USAGE)
    sys.stderr.flush()
    raise ApplyError(message, _USAGE_EXIT, reported=True)


def _next(arguments: Sequence[str], index: int, token: str) -> str:
    """Return the value after ``token``, or the empty string when it is the last token."""
    if index + 1 >= len(arguments):
        _usage_error(f"{token} requires a non-empty value")
    return arguments[index + 1]


def _usage() -> None:
    """Print the usage text."""
    sys.stdout.write(_USAGE)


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
