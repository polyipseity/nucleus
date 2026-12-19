"""The ``nucleus apply`` entry point: subcommands, flags, phases, and history.

The shell entry point owned all of this. Each phase lives in its own module now,
and this one keeps the ordering, the history record, and the exit status, which
are the three things an operator and `nucleus apply status` observe.
"""

import getpass
import os
import platform
import re
import signal
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from types import FrameType

from nucleus import Invocation
from nucleus.core import jsonio, output
from nucleus.core.output import Level
from nucleus_apply import (
    activation,
    console,
    diagnostics,
    env,
    gates,
    health,
    history,
    nix,
    post_apply,
    preflight,
    prek,
    rebuild,
    store,
    terminal,
)
from nucleus_apply.console import ApplyError
from nucleus_macos import cli as macos_cli
from nucleus_svc import caddy_trust

"""Public API of this module."""
__all__ = ("main",)

"""The label every line this command writes carries."""
_COMMAND = "apply"

"""The usage text ``nucleus apply --help`` prints."""
_USAGE = """Usage: nucleus apply [subcommand] [options]

Subcommands:
  apply                     Apply the Nix configuration (default).
  record --result success|failure [--phase <name>]
                            Append one history record (used by the Windows apply).
  status [--history N] [--json]
                            Show apply history (read-only). Default: newest record.
                            --history N  show the N newest records, most recent first
                            --json       emit {"version":1,"entries":[...]}
  health-check [options]    Run pre-flight health checks.
                            --min-free-bytes <bytes>
                                                  minimum free bytes required at the repo filesystem (default: 16000000000)
                            --secret-health|--no-secret-health
                                                  enable or disable secret decryption checks (default: on)
                            --log-health          enable log health checks
                            --store-audit|--no-store-audit
                                                  enable or disable the Nix store baseline report
                            -h, --help            show this help
  audit-store               Report Nix store baseline.
  diagnostics <output-file> [failure-message-file]
                            Collect the evidence for a failed apply into
                            <output-file>: the nix version and caching keys, the
                            effective config files, the failing derivation from
                            the captured message, the newest deriver from the
                            eval-cache database, the eval-cache listing, and the
                            process list. Reads nothing and changes nothing.

Apply options:
  --ai-sync|--no-ai-sync
  --replica-sync|--no-replica-sync
  --store-audit|--no-store-audit
  --health-check|--no-health-check
                            run or skip pre-rebuild/pre-build health checks (default: on)
  --min-free-bytes <bytes>
                            forward the minimum free-bytes threshold to apply-time health checks
  --target-user=<name>
  --username=<name>
  --vm-sync|--no-vm-sync
  --vm-setup|--no-vm-setup
  -h, --help                Show this help.
"""

"""The subcommands that shift their name before their own flag parse."""
_SUBCOMMANDS = ("health-check", "audit-store", "record", "status")

"""The exit code for a caller mistake, which retrying correctly can fix."""
_USAGE_EXIT = 2

"""The status a SIGINT reports, matching the shell's trap."""
_SIGINT_STATUS = 130

"""The status a SIGTERM reports, matching the shell's trap."""
_SIGTERM_STATUS = 143

"""The shape of a value the shell accepted as a positive byte count."""
_POSITIVE = re.compile(r"[1-9][0-9]*")


@dataclass(slots=True)
class _Options:
    """The apply flags, with the shell's defaults."""

    ai_sync: bool = True
    replica_sync: bool = False
    vm_sync: bool = True
    vm_setup: bool = False
    store_audit: bool = False
    health_check: bool = True
    min_free_bytes: str = ""
    target_user: str = ""
    username: str = ""
    help: bool = False


@dataclass(slots=True)
class _HistoryState:
    """The record endpoint: the phase in flight and whether a record exists."""

    root: Path
    host: str
    user: str
    phase: str = "preflight"
    recorded: bool = False

    def record_success(self) -> None:
        """Record one successful apply, warning when the record cannot be written."""
        try:
            history.record("success", "", self.root, self.host, self.user)
        except history.HistoryError:
            console.warn("failed to record apply success", label="apply-history")
        self.recorded = True

    def record_failure(self) -> None:
        """Record one failed apply at the phase in flight, best effort.

        WHY nothing is reported: the run is already ending with the failure that
        matters, and a record that cannot be written must not replace it. The
        shell suppressed the same write.
        """
        try:
            history.record("failure", self.phase, self.root, self.host, self.user)
        except history.HistoryError, OSError:
            return
        self.recorded = True


class _Interrupted(Exception):
    """A signal that ends the run with the status the shell's trap used."""

    def __init__(self, status: int) -> None:
        """Hold the status this interruption reports."""
        super().__init__(f"interrupted with status {status}")
        self.status = status


def main(invocation: Invocation) -> int:
    """Run ``nucleus apply`` and return its exit code, never raising for a caller mistake."""
    try:
        # WHY before the apply pre-flight: the evidence collector exists for a
        # failed apply, so it has to run in whatever context that failure left,
        # root included. It reads and writes one report file and changes nothing,
        # and the pre-flight's git assumptions do not hold there.
        if invocation.args[:1] == ("diagnostics",):
            return diagnostics.run(invocation.args[1:])
        if invocation.args[:1] == ("internal",):
            return _internal(invocation.args[1:])
        preflight.ensure_not_root()
        root = env.repository_root()
        os.environ["NUCLEUS_REPO_ROOT"] = str(root)
        preflight.ensure_live_checkout(root, invocation.args)
        env.ensure_environment(root)
        return _dispatch(invocation)
    except ApplyError as error:
        _report_unwritten(error)
        return error.code
    except _Interrupted as interruption:
        return interruption.status


def _internal(arguments: Sequence[str]) -> int:
    """Run one hidden activation hook or macOS activation step."""
    if arguments[:1] == ("macos",):
        return macos_cli.main(arguments[1:])
    if len(arguments) != 2:
        console.error("internal requires <hook> <paths-json>")
    hook, document = arguments
    return activation.run(hook, Path(document))


def _dispatch(invocation: Invocation) -> int:
    """Route the first argument to its subcommand, defaulting to the apply flow."""
    arguments = invocation.args
    action = arguments[0] if arguments else "apply"
    if action in _SUBCOMMANDS:
        rest = arguments[1:]
        match action:
            case "health-check":
                return _health_check(rest)
            case "audit-store":
                return _audit_store()
            case "record":
                return _record(rest)
            case _:
                return _status(rest)
    return _apply(arguments)


def _health_check(arguments: Sequence[str]) -> int:
    """Run the standalone health check the apply pre-flight calls."""
    root = env.repository_root()
    options = _HealthOptions()
    index = 0
    while index < len(arguments):
        token = arguments[index]
        match token:
            case "-h" | "--help":
                _usage()
                return 0
            case "--min-free-bytes":
                if index + 1 >= len(arguments):
                    console.error("--min-free-bytes requires a value")
                index += 1
                options.min_free_bytes = arguments[index]
                if not _positive(options.min_free_bytes):
                    console.error(
                        "--min-free-bytes requires a positive integer value in bytes"
                    )
            case "--min-free-bytes=":
                console.error("--min-free-bytes requires a non-empty value")
            case _ if token.startswith("--min-free-bytes="):
                options.min_free_bytes = token.removeprefix("--min-free-bytes=")
                if not _positive(options.min_free_bytes):
                    console.error(
                        "--min-free-bytes requires a positive integer value in bytes"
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
            case _:
                console.error(f"unsupported argument '{token}'")
        index += 1
    health.run(
        root,
        min_free_bytes=int(options.min_free_bytes or env.DEFAULT_HEALTH_MIN_FREE_BYTES),
        secret_health=options.secret_health,
        log_health=options.log_health,
        store_audit=options.store_audit,
    )
    console.done()
    return 0


def _audit_store() -> int:
    """Report the Nix store baseline without touching anything."""
    store.audit(env.repository_root())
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
    override = os.environ.get("NUCLEUS_HOST")
    if bool(override):
        return override
    return {"darwin": "MacBook", "linux": "NixOS", "win32": "Windows"}.get(
        sys.platform, ""
    )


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
    # WHY emptiness means absent: the shell tests `[ -n "$_ds_history_n" ]`, so
    # `--history=` and `--history ''` fall back to the newest record instead of
    # failing the integer check.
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
    return tuple(reversed(entries[len(entries) - count :]))


@dataclass(slots=True)
class _HealthOptions:
    """The health-check flags, with the shell's defaults."""

    min_free_bytes: str = ""
    secret_health: bool = True
    log_health: bool = False
    store_audit: bool = False


def _apply(arguments: Sequence[str]) -> int:
    """Parse the apply flags, then run the host's phase order."""
    options = _parse_apply(arguments)
    if options.help:
        _usage()
        return 0
    if options.username:
        os.environ["NUCLEUS_USERNAME"] = options.username
    run = _HistoryState(
        root=env.repository_root(),
        host=env.host_name(),
        user=_login(),
    )
    system = platform.system()
    match system:
        case "Darwin":
            return _with_signals(run, lambda: _darwin(run, options))
        case "Linux":
            return _with_signals(run, lambda: _linux(run, options))
        case _:
            console.error(f"unsupported OS '{system}'")


def _with_signals(run: _HistoryState, phases: Callable[[], None]) -> int:
    """Run ``phases`` with the shell's failure record and signal statuses.

    The record is the shell's exit trap: any run that ends without a success
    record leaves a failure behind, so an exception neither branch below names
    is recorded too instead of exiting untracked.
    """
    previous = {
        number: signal.signal(number, _raise_for(number))
        for number in (signal.SIGINT, signal.SIGTERM)
    }
    try:
        phases()
    except ApplyError as error:
        if not error.reported and str(error):
            _write_error(str(error))
        return error.code
    except _Interrupted as interruption:
        return interruption.status
    finally:
        _finish(run)
        for number, handler in previous.items():
            signal.signal(number, handler)
    return 0


def _finish(run: _HistoryState) -> None:
    """Record the failure the shell's exit trap recorded, once."""
    if not run.recorded:
        run.record_failure()


def _raise_for(number: int) -> Callable[[int, FrameType | None], None]:
    """Return a signal handler that ends the run with the trap's status."""
    status = _SIGINT_STATUS if number == signal.SIGINT else _SIGTERM_STATUS

    def handler(signum: int, frame: FrameType | None) -> None:
        """Abandon the run; the frame is part of the signal API and unused."""
        raise _Interrupted(status)

    return handler


def _darwin(run: _HistoryState, options: _Options) -> None:
    """Run the nix-darwin order: keys, health, pre-build, pins, rebuild, post-apply."""
    if options.target_user:
        console.say(
            "--target-user is ignored on Darwin system rebuilds (host-level "
            "configuration selects the Home Manager user)."
        )
    keepalive: nix.SudoKeepalive | None = _keepalive()
    started = False
    try:
        preflight.install_host_keys(run.root)
        _pre_rebuild(run, options)
        started = preflight.linux_builder(run.root)
        rebuild.install_repo_root(run.root, run.host)
        cleared = gates.clear(run.root, run.host)
        run.phase = "rebuild"
        rebuild.rebuild(run.root, as_root=True, app="darwin-rebuild", flake="MacBook")
        gates.repair(run.root, run.host, cleared)
        run.phase = "post-apply"
        _post_rebuild(run, options, "sudo", "MacBook")
    finally:
        if started:
            preflight.stop_linux_builder(run.root)
        if keepalive is not None:
            keepalive.stop()


def _linux(run: _HistoryState, options: _Options) -> None:
    """Run the NixOS order, or the standalone Home Manager order on plain Linux."""
    if _nixos():
        if options.target_user:
            console.say(
                "--target-user is ignored on NixOS system rebuilds (host-level "
                "configuration selects the Home Manager user)."
            )
        keepalive: nix.SudoKeepalive | None = _keepalive()
        try:
            preflight.install_host_keys(run.root)
            _pre_rebuild(run, options)
            rebuild.install_repo_root(run.root, run.host)
            cleared = gates.clear(run.root, run.host)
            run.phase = "rebuild"
            rebuild.rebuild(run.root, as_root=True, app="nixos-rebuild", flake="NixOS")
            gates.repair(run.root, run.host, cleared)
            run.phase = "post-apply"
            _post_rebuild(run, options, "sudo", "NixOS")
        finally:
            if keepalive is not None:
                keepalive.stop()
        return
    user = options.target_user or os.environ.get("NUCLEUS_USERNAME") or run.user
    _pre_rebuild(run, options)
    cleared = gates.clear(run.root, run.host)
    run.phase = "rebuild"
    rebuild.switch(run.root, as_root=False, app="home-manager", flake=user)
    gates.repair(run.root, run.host, cleared)
    run.phase = "post-apply"
    _post_rebuild(run, options, "user", "NixOS")


def _pre_rebuild(run: _HistoryState, options: _Options) -> None:
    """Run the phases that precede the rebuild, in the shell's order."""
    rebuild.run_health_check(
        run.root,
        enabled=options.health_check,
        store_audit=options.store_audit,
        min_free_bytes=options.min_free_bytes,
    )
    rebuild.pre_build(run.root, run.host, options.target_user)
    rebuild.pin_flake_inputs(run.root)
    rebuild.pin_devshell(run.root)


def _post_rebuild(
    run: _HistoryState, options: _Options, trust: str, manual_host: str
) -> None:
    """Run the phases that follow the rebuild, ending with the success record."""
    rebuild.install_repo_root(run.root, run.host)
    terminal.run(env.user_root())
    _prek_hooks(run.root)
    _caddy_trust(trust)
    outcome = post_apply.run(
        run.root,
        ai_sync=options.ai_sync,
        replica_sync=options.replica_sync,
        vm_sync=options.vm_sync,
        vm_setup=options.vm_setup,
        manual_host=manual_host,
    )
    if not outcome.ok:
        run.phase = f"post-apply:{','.join(outcome.failed)}"
        raise ApplyError("", 1)
    run.record_success()


def _prek_hooks(root: Path) -> None:
    """Install the prek hooks the rebuild's activation expects."""
    prek.install_hooks(root)


def _caddy_trust(mode: str) -> None:
    """Trust the local CA, warning rather than failing when it does not take."""
    if caddy_trust.run((mode,)) != 0:
        # WHY a warning: apply succeeds without local CA trust.
        console.warn(
            "local CA trust did not take (continuing without failing apply)",
            label="caddy-trust",
        )


def _keepalive() -> nix.SudoKeepalive | None:
    """Start the sudo keepalive that keeps a long rebuild authenticated."""
    return nix.keepalive()


def _nixos() -> bool:
    """Return whether this Linux host carries a NixOS system."""
    return Path("/etc/NIXOS").is_file()


def _login() -> str:
    """Return the invoking user's login name, as ``id -un`` reports it."""
    return getpass.getuser()


def _positive(value: str) -> bool:
    """Return whether ``value`` matches the shell's positive-integer pattern."""
    return _POSITIVE.fullmatch(value) is not None


def _parse_apply(arguments: Sequence[str]) -> _Options:
    """Return the apply flags ``arguments`` carries, reporting an unknown one."""
    options = _Options()
    if os.environ.get("NUCLEUS_HEALTH_CHECK_STORE_AUDIT") == "1":
        options.store_audit = True
    index = 0
    while index < len(arguments):
        token = arguments[index]
        match token:
            case "-h" | "--help":
                options.help = True
            case "--ai-sync":
                options.ai_sync = True
            case "--no-ai-sync":
                options.ai_sync = False
            case "--replica-sync":
                options.replica_sync = True
            case "--no-replica-sync":
                options.replica_sync = False
            case "--vm-sync":
                options.vm_sync = True
            case "--no-vm-sync":
                options.vm_sync = False
            case "--vm-setup":
                options.vm_setup = True
            case "--no-vm-setup":
                options.vm_setup = False
            case "--store-audit":
                options.store_audit = True
            case "--no-store-audit":
                options.store_audit = False
            case "--health-check":
                options.health_check = True
            case "--no-health-check":
                options.health_check = False
            case "--min-free-bytes":
                if index + 1 >= len(arguments):
                    console.error("--min-free-bytes requires a value")
                index += 1
                options.min_free_bytes = arguments[index]
                if not _positive(options.min_free_bytes):
                    console.error(
                        "--min-free-bytes requires a positive integer value in bytes"
                    )
            case _ if token.startswith("--min-free-bytes="):
                options.min_free_bytes = token.removeprefix("--min-free-bytes=")
                if not options.min_free_bytes:
                    console.error("--min-free-bytes requires a non-empty value")
                if not _positive(options.min_free_bytes):
                    console.error(
                        "--min-free-bytes requires a positive integer value in bytes"
                    )
            case "--target-user" | "--username":
                name = token.removeprefix("--")
                value = _next(arguments, index, token)
                index += 1
                if token == "--target-user":
                    options.target_user = value
                else:
                    options.username = value
                if not value:
                    console.error(f"--{name} requires a non-empty value")
            case _ if token.startswith(("--target-user=", "--username=")):
                name, _, value = token.partition("=")
                if not value:
                    console.error(f"{name} requires a non-empty value")
                if name == "--target-user":
                    options.target_user = value
                else:
                    options.username = value
            case _:
                console.error(f"unsupported argument '{token}'")
        index += 1
    return options


def _next(arguments: Sequence[str], index: int, token: str) -> str:
    """Return the value after ``token``, or the empty string when it is the last token."""
    if index + 1 >= len(arguments):
        # WHY a reported value rather than an index error: the shell read an
        # unset positional here, and a caller mistake must stay a usage message.
        console.error(f"{token} requires a non-empty value")
    return arguments[index + 1]


def _usage() -> None:
    """Print the usage text, as ``usage`` did."""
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
