"""The Windows apply: the ordered convergence one elevated session runs.

One interpreter runs the whole apply, so a step's session mutation reaches the
steps after it without starting a second process. The order below is the
convergence sequence, and each step's arguments are fixed by that order.

The privilege contract is the entry's, in :mod:`nucleus_windows.entry`. Every
step reaches the module that owns it through
:func:`nucleus_windows.service_entries.run`, except the post-activation jobs,
which run in this process through
:func:`nucleus.core.post_activation.run`, so this module decides only the order.
"""

import getpass
import os
import shlex
import sys
import tempfile
import traceback
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import cast

from nucleus import Invocation
from nucleus.core import cli as core_cli
from nucleus.core import (
    frames,
    output,
    post_activation,
    process,
    space,
    stream,
    sudo,
    users,
)
from nucleus.core.cli import CommandSpec, Option, Parsed, UsageError
from nucleus.core.jsonio import JSON
from nucleus.core.output import Level
from nucleus_apply import STATUS_SUBCOMMAND, history, post_apply, runlog, stages
from nucleus_svc import log_management
from nucleus_windows import (
    config_deploy,
    executable,
    managed_paths,
    managed_services,
    service_entries,
    setup_pi,
    tooling,
    user_registry,
    user_services,
    wallpapers,
)
from nucleus_windows import post_activation as windows_post_activation
from nucleus_windows import space as windows_space
from nucleus_windows.secrets import decrypt as secrets_decrypt

"""Public API of this module."""
__all__ = ("COMMAND_SPEC", "main")

"""The label every line this command writes carries."""
_COMMAND = "apply"

"""The host name the apply records and passes to the host-keyed steps."""
_HOST = "Windows"

"""The usage text ``-h`` and ``--help`` print."""

"""The verbose stages an apply run selects between."""
_STAGES = tuple(identity.id for identity in stages.APPLY_PHASES)

"""The maximum child lines the hidden failure tail carries."""
_TAIL_LINES = 20

"""The maximum UTF-8 bytes the hidden failure tail carries."""
_TAIL_BYTES = 4096

"""The DSC files the host applies when no ``-ConfigFile`` is given, in order."""
_DEFAULT_CONFIG_FILES = (
    "system/env.dsc.yml",
    "system/scheduler.dsc.yml",
    "system/scheduler-user.dsc.yml",
    "system/developer-mode.dsc.yml",
    "system/firewall.dsc.yml",
    "system/taskbar.dsc.yml",
    "system/computer-name.dsc.yml",
    "system/long-paths.dsc.yml",
    "system/storage-sense.dsc.yml",
    "system/font-substitutes.dsc.yml",
    "system/remote-desktop.dsc.yml",
    "system/power-policy.dsc.yml",
    "system/hyperv.dsc.yml",
    "system/packages.dsc.yml",
)

"""The DSC files the lockfile pins before WinGet sees them."""
_LOCKED_CONFIG_FILES = (
    "system/computer-name.dsc.yml",
    "system/developer-mode.dsc.yml",
    "system/firewall.dsc.yml",
    "system/font-substitutes.dsc.yml",
    "system/long-paths.dsc.yml",
    "system/remote-desktop.dsc.yml",
    "system/scheduler-user.dsc.yml",
    "system/scheduler.dsc.yml",
    "system/storage-sense.dsc.yml",
    "system/taskbar.dsc.yml",
)

"""The DSC file whose WinGet package set the declared registry narrows."""
_PACKAGES_CONFIG = "system/packages.dsc.yml"

"""The directory below the configuration directory that holds pinned copies."""
_GENERATED = ".generated"

"""The suffixes a DSC file name carries before and after the pinned copy renames it."""
_DSC_SUFFIX = ".dsc.yml"

"""The suffix a pinned copy appends in place of the source suffix."""
_LOCKED_SUFFIX = ".locked.dsc.yml"

"""The lockfile that pins every converted WinGet package."""
_LOCKFILE = Path("src") / "lockfiles" / "lockfile.json"

"""The service registry, which declares the camilladsp port and the log roots."""
_SERVICES_JSON = Path("src") / "nucleus_svc" / "services.json"

"""The SOPS configuration the host-age-key registration rewrites."""
_SOPS_YAML = ".sops.yaml"

"""The plugin checkout whose skills layer over the committed ones."""
_SUPERPOWERS_SKILLS = ("plugins", "superpowers", "skills")

"""The flags that take no value, as the option dataclass spells them."""
_SWITCHES = frozenset(
    {
        "--no-ai-sync",
        "--no-optional-parity",
        "--no-secrets-parity",
        "--no-system-parity",
        "--no-user-state-parity",
        "--no-vm-sync",
        "--replica-sync",
        "--vm-setup",
    }
)

"""The declarative grammar of ``nucleus apply`` on Windows."""
COMMAND_SPEC = CommandSpec(
    name="apply",
    summary="Apply the Nix configuration for this host.",
    description=(
        "Apply the Nix configuration on Windows, record the outcome in the "
        "apply history, or show that history."
    ),
    options=(
        Option(
            long="--user",
            short=None,
            dest="user",
            takes_value=True,
            repeatable=True,
            help="Configure this user; repeatable, defaults to the session user.",
            metavar="NAME",
        ),
        Option(
            long="--config-file",
            short=None,
            dest="config_file",
            takes_value=True,
            repeatable=True,
            help="Apply this DSC file; repeatable, defaults to the host set.",
            metavar="FILE",
            platforms=("windows",),
        ),
        Option(
            long="--no-optional-parity",
            short=None,
            dest="no_optional_parity",
            takes_value=False,
            help="Skip the secrets, user-state, and system parity groups.",
            platforms=("windows",),
        ),
        Option(
            long="--no-secrets-parity",
            short=None,
            dest="no_secrets_parity",
            takes_value=False,
            help="Skip the per-user secret materialization.",
            platforms=("windows",),
        ),
        Option(
            long="--no-user-state-parity",
            short=None,
            dest="no_user_state_parity",
            takes_value=False,
            help="Skip the per-user home convergence.",
            platforms=("windows",),
        ),
        Option(
            long="--no-system-parity",
            short=None,
            dest="no_system_parity",
            takes_value=False,
            help="Skip the machine-level remote-access and power steps.",
            platforms=("windows",),
        ),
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
            long="--no-vm-sync",
            short=None,
            dest="no_vm_sync",
            takes_value=False,
            help="Disable the post-apply VM config refresh.",
        ),
        Option(
            long="--vm-setup",
            short=None,
            dest="vm_setup",
            takes_value=False,
            help="Provision the VMs fully in the post-apply.",
        ),
        Option(
            long="--min-free-bytes",
            short=None,
            dest="min_free_bytes",
            takes_value=True,
            help=(
                "Require this many free bytes on the system drive "
                f"(default: {space.minimum(space.load())})."
            ),
            metavar="BYTES",
            value_type="bytes",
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
        Option(
            long="--help",
            short="-h",
            dest="help",
            takes_value=False,
            help="Show help.",
        ),
        Option(
            long="--params-json",
            short=None,
            dest="params_json",
            takes_value=True,
            hidden=True,
            help="Read the elevated re-launch values from this document.",
            metavar="FILE",
            value_type="path",
            platforms=("windows",),
        ),
    ),
    subcommands=(STATUS_SUBCOMMAND,),
    default_action="apply",
)


class _ApplyError(RuntimeError):
    """A step failed, so the apply stops and reports it."""

    def __init__(
        self,
        message: str,
        *,
        step: str = "",
        operation: str | None = None,
        status: int | None = None,
        completed: process.Completed | None = None,
    ) -> None:
        """Hold the summary fields and any completed child that carries a tail."""
        super().__init__(message)
        self.step = step
        self.operation = operation
        self.status = status
        self.completed = completed


@dataclass(slots=True)
class _RunState:
    """The run log, report, stage, and step shared by the failure boundary."""

    log: runlog.RunLog | None = None
    report: stream.Report | None = None
    stage: str = "pre-apply"
    step: str = ""


@dataclass(frozen=True, slots=True)
class _Options:
    """Everything the command line selects."""

    users: tuple[str, ...] = ()
    """The users to configure; empty means the session user alone."""

    config_files: tuple[str, ...] = _DEFAULT_CONFIG_FILES
    """The DSC files to apply, in order."""

    no_optional_parity: bool = False
    """Whether to skip the secrets, user-state, and system groups together."""

    no_secrets_parity: bool = False
    """Whether to skip the per-user secret materialization."""

    no_user_state_parity: bool = False
    """Whether to skip the per-user home convergence."""

    no_system_parity: bool = False
    """Whether to skip the machine-level remote-access and power steps."""

    no_ai_sync: bool = False
    """Whether to skip the post-apply model sync."""

    replica_sync: bool = False
    """Whether to run the post-apply replica sync now."""

    no_vm_sync: bool = False
    """Whether to skip the post-apply VM config refresh."""

    vm_setup: bool = False
    """Whether to provision the VMs fully in the post-apply."""

    min_free_bytes: str = ""
    """The optional nonnegative free-byte threshold override."""

    verbose: tuple[str, ...] = ()
    """The stages ``--verbose`` selected, empty when output stays summarized."""

    help: bool = False
    """Whether the caller asked for the usage text."""

    @property
    def secrets(self) -> bool:
        """Whether the per-user secret materialization runs."""
        return not (self.no_secrets_parity or self.no_optional_parity)

    @property
    def user_state(self) -> bool:
        """Whether the per-user home convergence runs."""
        return not (self.no_user_state_parity or self.no_optional_parity)

    @property
    def system(self) -> bool:
        """Whether the machine-level remote-access and power steps run."""
        return not (self.no_system_parity or self.no_optional_parity)


@dataclass(frozen=True, slots=True)
class _Paths:
    """The locations, executables, and identity the steps read."""

    repo_root: Path
    """The live checkout being applied."""

    config_dir: Path
    """The directory holding the host's DSC files."""

    secrets_dir: Path
    """The directory holding the encrypted secret files."""

    machine_ssh_key: Path
    """The machine's SSH host key, which proves the age recipient."""

    primary_ssh_key: Path
    """The primary user's personal SSH key, or an empty path when unset."""

    sops: str
    """The resolved ``sops.exe``."""

    gpg: str
    """The resolved ``gpg.exe``."""

    ssh_keygen: str
    """The resolved ``ssh-keygen.exe``."""

    prek: str
    """The resolved ``prek``, or an empty string when it is on no candidate."""


class _History:
    """The apply-history record the run appends, and the phase it is in."""

    def __init__(self, root: Path, user: str) -> None:
        """Hold the record's identity and start in the pre-apply phase."""
        self._root = root
        self._user = user
        self.phase = "pre-apply"
        self.report: stream.Report | None = None

    def record_success(self) -> None:
        """Append one successful record, warning when it cannot be written."""
        try:
            history.record(
                "success",
                "",
                self._root,
                _HOST,
                self._user,
                report=self.report,
                stage="post-apply",
            )
        except (history.HistoryError, OSError) as error:
            _emit(f"failed to record apply success: {error}", Level.WARNING)

    def record_failure(self) -> None:
        """Append one failed record at the phase in flight, best effort.

        WHY nothing is reported: the run is already ending with the failure that
        matters, and a record that cannot be written must not replace it.
        """
        stage = self.phase if self.phase in _STAGES else "post-apply"
        try:
            history.record(
                "failure",
                self.phase,
                self._root,
                _HOST,
                self._user,
                report=self.report,
                stage=stage,
            )
        except history.HistoryError, OSError:
            return


def main(invocation: Invocation) -> int:
    """Run the Windows apply and return its exit code."""
    state = _RunState()
    try:
        log = runlog.RunLog.create(log_management.repo_root())
        state.log = log
        with log:
            try:
                parsed = core_cli.parse_invocation(
                    COMMAND_SPEC, invocation, allow_hidden=True
                )
                if parsed.help:
                    return core_cli.write_help(COMMAND_SPEC, parsed.command)
                options = _apply_options(parsed)
                _apply(options, log=log, state=state)
                return 0
            except UsageError as error:
                return core_cli.fail_usage(COMMAND_SPEC, error)
            except Exception as error:  # noqa: BLE001 - top-level failure boundary
                return _report_failure(error, state)
    except Exception as error:  # noqa: BLE001 - run-log failure boundary
        return _report_failure(error, state)


def _report_failure(error: Exception, state: _RunState) -> int:
    """Emit one F1 failure summary with fields and the hidden tail, then return 1."""
    if isinstance(error, process.CommandFailed):
        completed = error.completed
        operation = shlex.join(completed.argv)
        status = completed.returncode
        message = str(error)
        step = state.step
        detail: str | None = None
    elif isinstance(error, _ApplyError):
        completed = error.completed
        operation = (
            error.operation if error.operation is not None else error.step or state.step
        )
        status = error.status
        message = str(error)
        step = error.step or state.step
        detail = None
    elif isinstance(error, OSError):
        completed = None
        operation = state.step or state.stage
        status = None
        message = str(error)
        step = state.step
        detail = f"{type(error).__name__}: {error}"
    else:
        completed = None
        operation = state.step or state.stage
        status = None
        message = str(error)
        step = state.step
        detail = f"{type(error).__name__}: {error}"
    if (
        not isinstance(error, (process.CommandFailed, _ApplyError, OSError))
        and state.report is not None
        and state.report.shows(state.stage)
    ):
        _traceback(error)
    if detail is None and status is not None:
        detail = (
            f"{operation} failed with exit status {status}"
            if operation
            else f"{step} failed"
        )
    if detail is None:
        detail = message
    # WHY a name the detail opens with is dropped from the prefix: the detail
    # already names the failed phase or step, so prefixing it names one thing twice.
    labels = tuple(dict.fromkeys((state.stage, step)))
    prefix = "".join(
        f"{name}: "
        for name in labels
        if name and detail != name and not detail.startswith(f"{name} ")
    )
    hidden = state.report is None or not state.report.shows(state.stage)
    suffix = f", log: {state.log.path}" if state.log is not None and not hidden else ""
    _emit(f"{prefix}{detail}{suffix}", Level.ERROR)
    if hidden and state.log is not None:
        if completed is not None:
            source = completed.stderr.strip() or completed.stdout.strip()
            tail = _bounded_tail(source)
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


def _traceback(error: Exception) -> None:
    """Write a prefixed traceback for an unexpected exception."""
    paint = output.palette_for(sys.stderr, sys.stderr)
    for line in traceback.format_exception(error):
        for part in line.rstrip("\n").splitlines():
            sys.stderr.write(output.format_message(_COMMAND, part, paint=paint) + "\n")
    sys.stderr.flush()


def _options(arguments: Sequence[str]) -> _Options | None:
    """Parse the command line with the shared grammar, or answer ``None``."""
    try:
        parsed = core_cli.parse(COMMAND_SPEC, arguments, allow_hidden=True)
        if parsed.help:
            return _Options(help=True)
        return _apply_options(parsed)
    except UsageError:
        return None


def _apply_options(parsed: Parsed) -> _Options:
    """Return the apply options ``parsed`` carries."""
    switches = {
        flag: core_cli.flag(parsed, flag.removeprefix("--").replace("-", "_"))
        for flag in _SWITCHES
    }
    min_free_bytes = ""
    if "min_free_bytes" in parsed.values:
        min_free_bytes = _nonnegative(core_cli.value(parsed, "min_free_bytes"))
        if min_free_bytes == "":
            raise UsageError(
                "--min-free-bytes requires a nonnegative integer value in bytes",
                core_cli.render_usage(COMMAND_SPEC, command=parsed.command),
            )
    verbose = _verbose_stages(parsed)
    try:
        stream.Report.for_command(_STAGES, verbose, None)
    except ValueError as error:
        raise UsageError(
            f"invalid --verbose value: {error}, valid phases: {', '.join(_STAGES)}",
            core_cli.render_usage(COMMAND_SPEC, command=parsed.command),
        ) from error
    users = core_cli.values(parsed, "user")
    config_files = core_cli.values(parsed, "config_file") or _DEFAULT_CONFIG_FILES
    if any(not user for user in users):
        raise UsageError(
            "--user requires a non-empty value",
            core_cli.render_usage(COMMAND_SPEC, command=parsed.command),
        )
    if any(not path for path in config_files):
        raise UsageError(
            "--config-file requires a non-empty value",
            core_cli.render_usage(COMMAND_SPEC, command=parsed.command),
        )
    return _Options(
        users=users,
        config_files=config_files,
        no_optional_parity=switches["--no-optional-parity"],
        no_secrets_parity=switches["--no-secrets-parity"],
        no_user_state_parity=switches["--no-user-state-parity"],
        no_system_parity=switches["--no-system-parity"],
        no_ai_sync=switches["--no-ai-sync"],
        replica_sync=switches["--replica-sync"],
        no_vm_sync=switches["--no-vm-sync"],
        vm_setup=switches["--vm-setup"],
        min_free_bytes=min_free_bytes,
        verbose=verbose,
    )


def _verbose_stages(parsed: Parsed) -> tuple[str, ...]:
    """Return the selected verbose stages from the parsed option value."""
    raw = parsed.values.get("verbose")
    if raw is None:
        return ()
    if raw is True:
        return _STAGES
    if isinstance(raw, str):
        return tuple(raw.split(","))
    if isinstance(raw, tuple):
        tokens: list[str] = []
        for item in raw:
            tokens.extend(item.split(","))
        return tuple(tokens)
    raise TypeError("verbose is not a repeatable string option")


def _nonnegative(value: str) -> str:
    """Return the normalized nonnegative integer, or empty when ``value`` is invalid."""
    if not value or not value.isascii() or not value.isdigit():
        return ""
    return value.lstrip("0") or "0"


def _usage_error(message: str) -> None:
    """Write one F1 usage error and the usage line to stderr."""
    output.emit(
        _COMMAND,
        message,
        level=Level.ERROR,
        palette=output.palette(),
        stdout=sys.stdout,
        stderr=sys.stderr,
    )
    sys.stderr.write(core_cli.render_usage(COMMAND_SPEC) + "\n")
    sys.stderr.flush()


def _set_phase(
    record: _History, state: _RunState | None, stage: str, step: str
) -> None:
    """Track the current stage and step for both history and failure reporting."""
    record.phase = stage
    if state is not None:
        state.stage = stage
        state.step = step


def _apply(
    options: _Options,
    *,
    log: runlog.RunLog | None = None,
    state: _RunState | None = None,
) -> None:
    """Run every phase in order, recording the outcome in the apply history."""
    os.environ[sudo.NONINTERACTIVE_ENV] = "1"
    root = log_management.repo_root()
    os.environ["NUCLEUS_REPO_ROOT"] = str(root)
    os.environ["NUCLEUS_HOST"] = _HOST
    document = user_registry.assemble(root)
    paths = _paths(root, document)
    record = _History(root, getpass.getuser())
    report = (
        stream.Report.for_command(
            _STAGES, options.verbose, log.path, stream_failure_tail=False
        )
        if log is not None
        else None
    )
    record.report = report
    if state is not None:
        state.report = report
        state.stage = "pre-apply"
        state.step = "prerequisites"
    try:
        _set_phase(record, state, "pre-apply", "prerequisites")
        selected, config_files = _preflight(
            document, options, report=report, stage="pre-apply"
        )
        _set_phase(record, state, "pre-apply", "identity")
        _identity(paths, options, selected, report=report, stage="pre-apply")
        _set_phase(record, state, "pre-apply", "wallpapers")
        wallpaper = _wallpapers(paths, selected, report=report, stage="pre-apply")
        _set_phase(record, state, "apply", "dsc")
        cleared = _dsc(paths, config_files, wallpaper, report=report, stage="apply")
        _set_phase(record, state, "apply", "toolchains")
        _toolchains(paths, options, report=report, stage="apply")
        _set_phase(record, state, "apply", "user-surfaces")
        _user_surfaces(paths, options, selected, report=report, stage="apply")
        _set_phase(record, state, "apply", "services")
        _services(paths, options, selected, cleared, report=report, stage="apply")
    except BaseException:
        record.record_failure()
        raise
    failed: BaseException | None = None
    _set_phase(record, state, stages.POST_APPLY.id, "post-apply")
    try:
        _post_apply(paths, options, report=report, stage="post-apply")
    except BaseException as error:  # noqa: BLE001 - manual still runs after it
        failed = error
        record.record_failure()
    manual_failure: BaseException | None = None
    try:
        _manual(paths, record=record, state=state)
    except KeyboardInterrupt:
        raise
    except BaseException as error:  # noqa: BLE001 - the post-apply failure wins
        manual_failure = error
    finally:
        # WHY only a failed post-apply restores its stage: a manual-only failure
        # stays attributed to manual.
        if failed is not None:
            _set_phase(record, state, stages.POST_APPLY.id, "post-apply")
    if failed is not None:
        raise failed
    if manual_failure is not None:
        record.record_failure()
        raise manual_failure
    record.record_success()
    _emit("done", None)


def _preflight(
    document: Mapping[str, JSON],
    options: _Options,
    *,
    report: stream.Report | None = None,
    stage: str = "apply",
) -> tuple[tuple[user_registry.UserRecord, ...], tuple[str, ...]]:
    """Validate the requested users and return them with the DSC files to apply."""
    try:
        records = user_registry.user_records(document)
    except users.RegistryError as error:
        raise _ApplyError(str(error)) from error
    known = {record.name for record in records}
    for name in options.users:
        if name not in known:
            raise _ApplyError(
                f"user '{name}' not found in registry. Registered users: "
                f"{', '.join(sorted(known))}"
            )
    if not bool(document.get("primaryUser")):
        raise _ApplyError("no primary user marked, isPrimary=true in user registry")
    session = getpass.getuser()
    wanted = options.users or (session,)
    if session not in wanted:
        raise _ApplyError(
            f"current user '{session}' must be included in -Users, {', '.join(wanted)}"
        )
    selected = tuple(record for record in records if record.name in wanted)
    try:
        config_files = config_deploy.config_files(records, wanted, options.config_files)
    except config_deploy.ConfigDeployError as error:
        raise _ApplyError(str(error)) from error
    try:
        policy = space.load()
        minimum = (
            int(options.min_free_bytes)
            if options.min_free_bytes != ""
            else policy.min_free_bytes
        )
        windows_space.check_system_drive(minimum, report=report, stage=stage)
    except (space.SpaceError, windows_space.SpaceCheckError) as error:
        raise _ApplyError(str(error)) from error
    return selected, config_files


def _identity(
    paths: _Paths,
    options: _Options,
    users: tuple[user_registry.UserRecord, ...],
    *,
    report: stream.Report | None = None,
    stage: str = "apply",
) -> None:
    """Prove the machine identity, create each hub, and materialize secrets."""
    if options.system:
        _service(
            "ssh-host-key",
            "--key-path",
            str(paths.machine_ssh_key),
            "--timeout-seconds",
            "10",
            report=report,
            stage=stage,
        )
        _register_host_key(paths, report=report, stage=stage)
    # The per-user ~/.nucleus hub and its junctions need the elevated context.
    for user in users:
        _service(
            "misc",
            "--name",
            "hub",
            "--user-home",
            str(user.home),
            report=report,
            stage=stage,
        )
    if options.secrets:
        for user in users:
            _sync_user_secret(paths, user, report=report, stage=stage)
    else:
        _service(
            "secrets",
            "--repo-root",
            str(paths.repo_root),
            "--name",
            "remove-managed",
            "--users",
            ",".join(user.name for user in users),
            report=report,
            stage=stage,
        )
    for user in users:
        secret_file = paths.secrets_dir / "users" / f"{user.name}.yml"
        if not secret_file.is_file():
            continue
        _service(
            "secrets",
            "--repo-root",
            str(paths.repo_root),
            "--name",
            "verify",
            "--gpg-exe",
            paths.gpg,
            "--ssh-keygen-exe",
            paths.ssh_keygen,
            "--host-key-path",
            str(paths.machine_ssh_key),
            "--user",
            user.name,
            "--secrets-dir",
            str(paths.secrets_dir),
            report=report,
            stage=stage,
        )


def _register_host_key(
    paths: _Paths, *, report: stream.Report | None = None, stage: str = "apply"
) -> None:
    """Register the machine's SSH host key as a SOPS age recipient."""
    _service(
        "secrets",
        "--repo-root",
        str(paths.repo_root),
        "--name",
        "register-host-key",
        "--host-key-pub-path",
        f"{paths.machine_ssh_key}.pub",
        "--sops-exe",
        paths.sops,
        "--sops-yaml-path",
        str(paths.repo_root / _SOPS_YAML),
        "--secrets-dir",
        str(paths.secrets_dir),
        report=report,
        stage=stage,
    )


def _sync_user_secret(
    paths: _Paths,
    user: user_registry.UserRecord,
    *,
    report: stream.Report | None = None,
    stage: str = "apply",
) -> None:
    """Materialize one user's secrets from their own SSH key, else the primary's."""
    own_key = user.home / ".ssh" / f"ssh_personal_{user.name}"
    fallback = own_key if own_key.is_file() else paths.primary_ssh_key
    arguments = [
        "--repo-root",
        str(paths.repo_root),
        "--name",
        "sync-user",
        "--gpg-exe",
        paths.gpg,
        "--host-key-path",
        str(paths.machine_ssh_key),
        "--sops-exe",
        paths.sops,
        "--user",
        user.name,
    ]
    if str(fallback).strip():
        arguments += ["--ssh-key-fallback-path", str(fallback)]
    _service("secrets", *arguments, report=report, stage=stage)


def _wallpapers(
    paths: _Paths,
    users: tuple[user_registry.UserRecord, ...],
    *,
    report: stream.Report | None = None,
    stage: str = "apply",
) -> str:
    """Deploy the decrypted wallpapers and return the one that is now active.

    The deployed path feeds the DSC wallpaper resource, so it is read from the
    module rather than parsed back out of a step's console output.
    """
    session = getpass.getuser()
    record = next((user for user in users if user.name == session), None)
    if record is None:
        raise _ApplyError(f"current user '{session}' has no registry record")
    try:
        deployed = wallpapers.sync_inventory(
            repo_root=paths.repo_root,
            users=(session,),
            decrypt=lambda blob: wallpapers.plaintext(
                blob,
                decrypt=lambda path: service_entries.decrypted(
                    path,
                    repo_root=paths.repo_root,
                    gpg_exe=Path(paths.gpg),
                    host_key_path=paths.machine_ssh_key,
                    sops_exe=Path(paths.sops),
                    primary_ssh_key_path=paths.primary_ssh_key or None,
                    report=report,
                    stage=stage,
                ),
            ),
            report=report,
            stage=stage,
        )
        wallpapers.remove_stale(
            record.home / "Pictures" / "wallpapers",
            repo_root=paths.repo_root,
            user=session,
        )
    except (
        wallpapers.WallpaperError,
        secrets_decrypt.DecryptError,
        TypeError,
        ValueError,
    ) as error:
        raise _ApplyError(str(error)) from error
    return "" if deployed is None else str(deployed)


def _dsc(
    paths: _Paths,
    config_files: tuple[str, ...],
    wallpaper: str,
    *,
    report: stream.Report | None = None,
    stage: str = "apply",
) -> tuple[str, ...]:
    """Pin the DSC files from the lockfile, then apply them through DSC v3.

    Returns the services whose enable gates the pinning pass cleared, which the
    repair after the services converge restores.
    """
    _locked_documents(paths, report=report, stage=stage)
    # The gates are cleared before DSC so the rebuild sees enabled targets; no
    # target starts here, and the repair after the services runs once.
    cleared = managed_services.enable_managed_service_set(
        paths.repo_root / _SERVICES_JSON, _HOST, report=report, stage=stage
    )
    for name in _remapped(config_files):
        _service(
            "winget-configuration",
            "--config-path",
            str(paths.config_dir / name),
            "--wallpaper-path",
            wallpaper,
            "--existing-wallpaper",
            "",
            "--repo-root",
            str(paths.repo_root),
            "--user-root",
            managed_paths.user_root(os.environ),
            "--temp-dir",
            tempfile.gettempdir(),
            "--fallback-wallpaper",
            "",
            report=report,
            stage=stage,
        )
    _resize_application_log(report=report, stage=stage)
    return cleared


def _locked_documents(
    paths: _Paths, *, report: stream.Report | None = None, stage: str = "apply"
) -> None:
    """Write every lockfile-pinned copy of a DSC file the engine will apply."""
    lockfile = str(paths.repo_root / _LOCKFILE)
    for name in _LOCKED_CONFIG_FILES:
        target = _locked_path(paths, name)
        target.parent.mkdir(parents=True, exist_ok=True)
        _service(
            "winget-dsc",
            "--config-path",
            str(paths.config_dir / name),
            "--lockfile-path",
            lockfile,
            "--output-path",
            str(target),
            report=report,
            stage=stage,
        )
    packages = _locked_path(paths, _PACKAGES_CONFIG)
    packages.parent.mkdir(parents=True, exist_ok=True)
    arguments = [
        "--config-path",
        str(paths.config_dir / _PACKAGES_CONFIG),
        "--lockfile-path",
        lockfile,
        "--output-path",
        str(packages),
    ]
    for name in tooling.enabled_packages(paths.repo_root, _COMMAND):
        arguments += ["--enabled-packages", name]
    _service("winget-dsc", *arguments, report=report, stage=stage)


def _locked_path(paths: _Paths, config_file: str) -> Path:
    """Return where the pinned copy of ``config_file`` is written."""
    return paths.config_dir / _GENERATED / _pinned_name(config_file)


def _remapped(config_files: tuple[str, ...]) -> tuple[str, ...]:
    """Return the applied names, naming each pinned copy where one exists."""
    pinned = {
        name: f"{_GENERATED}/{_pinned_name(name)}" for name in _LOCKED_CONFIG_FILES
    }
    pinned[_PACKAGES_CONFIG] = f"{_GENERATED}/{_pinned_name(_PACKAGES_CONFIG)}"
    return tuple(pinned.get(name, name) for name in config_files)


def _pinned_name(config_file: str) -> str:
    """Return the pinned copy's file name."""
    return config_file.replace(_DSC_SUFFIX, _LOCKED_SUFFIX)


def _resize_application_log(
    *, report: stream.Report | None = None, stage: str = "apply"
) -> None:
    """Raise the Application event log's maximum size to 200 MiB.

    WHY the failure is ignored: a log that already carries the size exits
    non-zero, and the size is a ceiling rather than a state to converge.
    """
    stream.run(
        ("wevtutil", "sl", "Application", "/ms:209715200"),
        display=stream.Display.LIVE,
        label=_COMMAND,
        check=False,
        report=report,
        stage="apply",
    )


def _toolchains(
    paths: _Paths,
    options: _Options,
    *,
    report: stream.Report | None = None,
    stage: str = "apply",
) -> None:
    """Provision every toolchain the user-state steps below depend on."""
    root = str(paths.repo_root)
    session = getpass.getuser()
    _service(
        "setup",
        "--repo-root",
        root,
        "--name",
        "rustup",
        "--user",
        session,
        report=report,
        stage=stage,
    )
    _service(
        "setup", "--repo-root", root, "--name", "scoop", report=report, stage=stage
    )
    _service(
        "setup",
        "--repo-root",
        root,
        "--name",
        "cargo-binstall",
        report=report,
        stage=stage,
    )
    if options.user_state:
        _bun(paths, report=report, stage=stage)
        # pi itself is a bun global package, so it follows the bun step that
        # made the pi CLI reachable.
        _service(
            "setup", "--repo-root", root, "--name", "pi", report=report, stage=stage
        )
    _service("setup", "--repo-root", root, "--name", "uv", report=report, stage=stage)
    _service(
        "setup",
        "--repo-root",
        root,
        "--name",
        "harness-python",
        report=report,
        stage=stage,
    )
    _service(
        "setup",
        "--repo-root",
        root,
        "--name",
        "pwsh-modules",
        report=report,
        stage=stage,
    )
    _service(
        "setup", "--repo-root", root, "--name", "camilladsp", report=report, stage=stage
    )
    _service(
        "setup", "--repo-root", root, "--name", "camillagui", report=report, stage=stage
    )
    _service(
        "setup",
        "--repo-root",
        root,
        "--name",
        "source-builds",
        report=report,
        stage=stage,
    )
    _prek_hook(paths, report=report, stage=stage)


def _bun(
    paths: _Paths, *, report: stream.Report | None = None, stage: str = "apply"
) -> None:
    """Install the declared bun globals, after making DSC's bun resolve.

    WHY the explicit resolution: WinGet updates the persisted machine and user
    ``PATH`` while this elevated process still carries its startup one, so the
    step's own children would otherwise find no bun even though DSC installed it.
    """
    bun = setup_pi.installed_bun_executable()
    if not bun.strip():
        raise _ApplyError(
            "bun not found in the process PATH or the persisted User/Machine PATH, "
            "ensure the Oven-sh.Bun DSC package was installed before this setup step"
        )
    _prepend_path(str(Path(bun).parent))
    _service(
        "setup",
        "--repo-root",
        str(paths.repo_root),
        "--name",
        "bun",
        report=report,
        stage=stage,
    )


def _prek_hook(
    paths: _Paths, *, report: stream.Report | None = None, stage: str = "apply"
) -> None:
    """Create ``~/dev`` and install the declared repository's Git hooks."""
    arguments = [
        "setup-misc",
        "--home",
        str(Path.home()),
        "--enabled",
        "true",
        "--repository",
        str(paths.repo_root),
    ]
    if paths.prek:
        arguments += ["--prek-exe", paths.prek]
    _service(*arguments, report=report, stage=stage)


def _user_surfaces(
    paths: _Paths,
    options: _Options,
    users: tuple[user_registry.UserRecord, ...],
    *,
    report: stream.Report | None = None,
    stage: str = "apply",
) -> None:
    """Converge every per-user surface: skills, editors, configs, and clones."""
    root = str(paths.repo_root)
    session = getpass.getuser()
    parity = _enabled(options.user_state)
    for label in ("agents-config", "opencode-config", "pi-agent-config"):
        _service(
            "links",
            "--repo-root",
            root,
            "--user",
            session,
            "--label",
            label,
            "--enabled",
            parity,
            report=report,
            stage=stage,
        )
    _service(
        "superpowers-plugin",
        "--repo-root",
        root,
        "--enabled",
        parity,
        report=report,
        stage=stage,
    )
    for section in ("deepfilternet", "nltk", "qmd", "whisper"):
        _service(
            "artifacts",
            "--repo-root",
            root,
            "--section",
            section,
            "--enabled",
            parity,
            report=report,
            stage=stage,
        )
    _service(
        "agents-skill-manifest",
        "--repo-root",
        root,
        "--user",
        session,
        "--enabled",
        parity,
        "--extra-skills-source",
        str(Path(managed_paths.user_root(os.environ)).joinpath(*_SUPERPOWERS_SKILLS)),
        report=report,
        stage=stage,
    )
    _service(
        "links",
        "--repo-root",
        root,
        "--user",
        session,
        "--label",
        "cursor-config",
        "--enabled",
        parity,
        report=report,
        stage=stage,
    )
    _service(
        "clawhub-skill-manifest",
        "--repo-root",
        root,
        "--user",
        session,
        "--enabled",
        parity,
        report=report,
        stage=stage,
    )
    _service(
        "editors",
        "--repo-root",
        root,
        "--enabled",
        parity,
        "--username",
        session,
        "--vscode-config",
        "true",
        report=report,
        stage=stage,
    )
    _service(
        "editors",
        "--repo-root",
        root,
        "--enabled",
        parity,
        "--vscode-extensions",
        "true",
        report=report,
        stage=stage,
    )
    _service(
        "editors",
        "--repo-root",
        root,
        "--enabled",
        parity,
        "--cursor-extensions",
        "true",
        report=report,
        stage=stage,
    )
    _service(
        "setup-misc",
        "--home",
        str(Path.home()),
        "--enabled",
        parity,
        report=report,
        stage=stage,
    )
    _service(
        "editors",
        "--repo-root",
        root,
        "--enabled",
        parity,
        "--vscode-trust",
        "true",
        report=report,
        stage=stage,
    )
    _service(
        "editors",
        "--repo-root",
        root,
        "--enabled",
        parity,
        "--pi-trust",
        "true",
        report=report,
        stage=stage,
    )
    # check-suppress:config-method: method 3 (merge) -- LibreOffice owns
    # registrymodifications.xcu and overwrites it on exit, so a symlink would be
    # replaced; the merge keeps the user's own keys.
    _service(
        "libreoffice",
        "--repo-root",
        root,
        "--enabled",
        parity,
        report=report,
        stage=stage,
    )
    _service(
        "git-ssh",
        "--repo-root",
        root,
        "--host",
        _HOST,
        "--enabled",
        parity,
        "--system-drive",
        _environment("SystemDrive"),
        report=report,
        stage=stage,
    )
    _service(
        "app-configs",
        "--repo-root",
        root,
        "--app",
        "obsidian",
        "--enabled",
        parity,
        report=report,
        stage=stage,
    )
    # check-suppress:config-method: method 3 (merge) -- RimSort writes theme,
    # sorting, and window state into settings.json, so the merge preserves both
    # the managed and the app-owned keys.
    _service(
        "app-configs",
        "--repo-root",
        root,
        "--app",
        "rimsort",
        "--enabled",
        parity,
        "--host",
        _HOST,
        report=report,
        stage=stage,
    )
    _steamcmd(paths, options.user_state, users, report=report, stage=stage)
    _service(
        "app-configs",
        "--repo-root",
        root,
        "--app",
        "picard",
        "--enabled",
        parity,
        report=report,
        stage=stage,
    )
    # WHY QtPass goes through the merge: its settings live in the registry on
    # Windows, so a writable symlink has no target.
    # check-suppress:config-method: method 3 (merge) -- QtPass native settings
    # store shared with the POSIX settings JSON.
    _service(
        "qtpass", "--repo-root", root, "--enabled", parity, report=report, stage=stage
    )
    # After Git and SSH, so a clone sees the same secret and key ordering.
    _service(
        "dev-repos",
        "--repo-root",
        root,
        "--user",
        session,
        "--enabled",
        _enabled(options.user_state and _dev_repos_enabled(users, session)),
        report=report,
        stage=stage,
    )
    _service(
        "shell-profile",
        "--repo-root",
        root,
        "--user",
        session,
        "--enabled",
        parity,
        report=report,
        stage=stage,
    )
    # check-suppress:config-method: method 1 (writable symlink) -- the tool
    # configs below symlink the repository's own files.
    for config in ("bun", "direnv", "nextest", "rumdl", "starship", "uv"):
        _service(
            "user-configs",
            "--repo-root",
            root,
            "--config",
            config,
            "--enabled",
            parity,
            "--user",
            session,
            report=report,
            stage=stage,
        )
    _service(
        "user-configs",
        "--repo-root",
        root,
        "--config",
        "srt",
        "--enabled",
        "true",
        "--user",
        session,
        report=report,
        stage=stage,
    )
    _service(
        "hermes-config",
        "--repo-root",
        root,
        "--user",
        session,
        "--enabled",
        "true",
        *_identity_arguments(paths),
        report=report,
        stage=stage,
    )
    _service(
        "nucleus-app-shim",
        "--repo-root",
        root,
        "--enabled",
        parity,
        report=report,
        stage=stage,
    )
    _service(
        "safe-delete",
        "--repo-root",
        root,
        "--enabled",
        "true",
        report=report,
        stage=stage,
    )
    _service(
        "user-configs",
        "--repo-root",
        root,
        "--config",
        "claude",
        "--enabled",
        "true",
        "--user",
        session,
        report=report,
        stage=stage,
    )


def _steamcmd(
    paths: _Paths,
    user_state: bool,
    users: tuple[user_registry.UserRecord, ...],
    *,
    report: stream.Report | None = None,
    stage: str = "apply",
) -> None:
    """Provision SteamCMD where each selected user's RimSort settings expect it."""
    arguments = [
        "--enabled",
        _enabled(user_state),
        "--repo-root",
        str(paths.repo_root),
        "--host-key",
        _HOST,
        "--download",
        str(Path(tempfile.gettempdir()) / "steamcmd.zip"),
    ]
    if user_state:
        for user in users:
            arguments += ["--user", f"{user.name}={user.home}"]
    _service("steamcmd", *arguments, report=report, stage=stage)


def _dev_repos_enabled(
    users: tuple[user_registry.UserRecord, ...], session: str
) -> bool:
    """Return whether the session user declares the clone step enabled."""
    record = next((user for user in users if user.name == session), None)
    if record is None or not bool(record.dev_repos.get("repositories")):
        return False
    return bool(record.dev_repos.get("enable"))


def _services(
    paths: _Paths,
    options: _Options,
    users: tuple[user_registry.UserRecord, ...],
    cleared: tuple[str, ...],
    *,
    report: stream.Report | None = None,
    stage: str = "apply",
) -> None:
    """Converge the daemons, then restore the gates the DSC pass cleared."""
    root = str(paths.repo_root)
    session = getpass.getuser()
    record = next((user for user in users if user.name == session), None)
    if record is None:
        raise _ApplyError(f"current user '{session}' has no registry record")
    parity = _enabled(options.user_state)
    _service(
        "litellm",
        "--repo-root",
        root,
        "--enabled",
        "true",
        "--secrets-dir",
        str(paths.secrets_dir),
        *_identity_arguments(paths),
        report=report,
        stage=stage,
    )
    # After the harness configs sync, so each harness's final shape is known
    # before the model slots are merged into it.
    _service(
        "harness-models",
        "--repo-root",
        root,
        "--host",
        _HOST,
        "--home",
        str(record.home),
        "--master-key-file",
        str(_program_data() / "nucleus" / "secrets" / "env_litellm_master_key"),
        "--enabled",
        parity,
        report=report,
        stage=stage,
    )
    _service(
        "rv-packages",
        "--repo-root",
        root,
        "--enabled",
        parity,
        report=report,
        stage=stage,
    )
    if options.user_state:
        _service(
            "cloud-drives",
            "--repo-root",
            root,
            "--enabled",
            "true",
            report=report,
            stage=stage,
        )
    # The health re-arm clears each scope's instance records so no blocked state
    # or loop history survives an apply, matching the POSIX resetServiceHealth
    # steps.  Windows elevated deployment resets both scopes explicitly.
    _service("service-health", "--scope", "user", report=report, stage=stage)
    _service("service-health", "--scope", "system", report=report, stage=stage)
    _service(
        "ensure-log-dir",
        "--services-json",
        str(paths.repo_root / _SERVICES_JSON),
        "--repo-root",
        root,
        report=report,
        stage=stage,
    )
    _service(
        "caddy", "--repo-root", root, "--enabled", "true", report=report, stage=stage
    )
    _service(
        "caddy-ca", "--repo-root", root, "--enabled", "true", report=report, stage=stage
    )
    _service(
        "jellyfin-accounts",
        "--repo-root",
        root,
        *_identity_arguments(paths),
        report=report,
        stage=stage,
    )
    _service(
        "jellyfin-libraries",
        "--repo-root",
        root,
        *_identity_arguments(paths),
        report=report,
        stage=stage,
    )
    _service(
        "symlink-manifest",
        "--repo-root",
        root,
        "--enabled",
        parity,
        report=report,
        stage=stage,
    )
    home = _environment("USERPROFILE")
    _service(
        "discord-music-rpc",
        "--enabled",
        parity,
        "--user",
        session,
        report=report,
        stage=stage,
    )
    try:
        port = str(user_services.port_from_services(paths.repo_root / _SERVICES_JSON))
    except (TypeError, ValueError) as error:
        raise _ApplyError(str(error)) from error
    _service(
        "camilladsp-service",
        "--enabled",
        parity,
        "--home",
        home,
        "--port",
        port,
        report=report,
        stage=stage,
    )
    _service(
        "camilladsp-heartbeat",
        "--enabled",
        parity,
        "--port",
        port,
        report=report,
        stage=stage,
    )
    _service(
        "camilladsp-gui",
        "--enabled",
        parity,
        "--home",
        home,
        report=report,
        stage=stage,
    )
    # Auto-start and icon visibility have one owner each, and that owner reads
    # apps.json, so these converge the same declaration macOS reads.
    _service(
        "autostart",
        "apply" if options.user_state else "disable-all",
        report=report,
        stage=stage,
    )
    _service(
        "menu-bar",
        "apply" if options.user_state else "disable-all",
        report=report,
        stage=stage,
    )
    # Input parity: en-US plus zh-HK Cangjie, switched with Win+Space because
    # Windows reserves it. That is the one accepted deviation from Ctrl+Space.
    _service("input-language", "--enabled", "true", report=report, stage=stage)
    _service(
        "redis", "--repo-root", root, "--enabled", "true", report=report, stage=stage
    )
    _service(
        "postgres", "--repo-root", root, "--enabled", "true", report=report, stage=stage
    )
    _service(
        "replica-task",
        "--repo-root",
        root,
        "--enabled",
        parity,
        report=report,
        stage=stage,
    )
    _service(
        "openssh", "--enabled", _enabled(options.system), report=report, stage=stage
    )
    # Re-run after sshd starts, which generates host keys on a fresh machine. It
    # is a no-op once the key is registered, so a first apply needs no second run.
    if options.system:
        _register_host_key(paths, report=report, stage=stage)
    _service("rdp", "--enabled", _enabled(options.system), report=report, stage=stage)
    # WHY the repair after the last service-mutating step: rdp stops TermService
    # when its parity is off, so the gates are restored only once every service
    # write has landed. It reports through its exit status, which ``_service``
    # already raises on.
    _service(
        "managed-services",
        "--name",
        "repair",
        "--registry-path",
        str(paths.repo_root / _SERVICES_JSON),
        "--host",
        _HOST,
        "--targets",
        ",".join(cleared),
        report=report,
        stage=stage,
    )
    _service(
        "power-policy",
        "--enabled",
        _enabled(options.system),
        report=report,
        stage=stage,
    )
    _service(
        "user-state",
        "path",
        "--directories",
        managed_paths.managed_path_directories(os.environ),
        "--enabled",
        parity,
        report=report,
        stage=stage,
    )
    _service(
        "wifi-mac", "--enabled", _enabled(options.system), report=report, stage=stage
    )
    # WHY in process: the job list is the Windows arm of the runner macOS uses, and
    # a service-entry hop would only add indirection around the same in-process call.
    post_activation.run(
        windows_post_activation.JOBS,
        package="nucleus_windows",
        report=report,
        stage=stage,
    )
    _service(
        "agent-host-shell",
        "--program-data",
        _environment("PROGRAMDATA"),
        report=report,
        stage=stage,
    )


def _manual(paths: _Paths, *, record: _History, state: _RunState | None) -> None:
    """Print the Windows manual as the fourth top-level phase's only step."""
    _set_phase(record, state, stages.MANUAL.id, stages.MANUAL_STEPS.id)
    with (
        frames.Phase(stages.MANUAL, post_apply.MANUAL_MESSAGE) as progress,
        frames.Step(stages.MANUAL_STEPS, progress),
    ):
        post_apply.manual(paths.repo_root, _HOST)


def _post_apply(
    paths: _Paths,
    options: _Options,
    *,
    report: stream.Report | None = None,
    stage: str = "apply",
) -> None:
    """Run the post-apply steps: verification, syncs, and GC.

    A failing step raises ``_ApplyError`` and fails the apply.
    """
    arguments = ["--repo-root", str(paths.repo_root)]
    for flag, wanted in (
        ("--no-ai-sync", options.no_ai_sync),
        ("--replica-sync", options.replica_sync),
        ("--vm-setup", options.vm_setup),
        ("--no-vm-sync", options.no_vm_sync),
    ):
        if wanted:
            arguments.append(flag)
    _service("post-apply", *arguments, report=report, stage=stage, operation="")


def _identity_arguments(paths: _Paths) -> tuple[str, ...]:
    """Return the identity chain every SOPS-decrypting step binds."""
    return (
        "--gpg-exe",
        paths.gpg,
        "--host-key-path",
        str(paths.machine_ssh_key),
        "--sops-exe",
        paths.sops,
        "--primary-ssh-key-path",
        str(paths.primary_ssh_key),
    )


def _paths(root: Path, document: Mapping[str, JSON]) -> _Paths:
    """Resolve every location, executable, and identity key the steps need.

    Raises:
        _ApplyError: When an executable cannot be resolved.
    """
    try:
        return _Paths(
            repo_root=root,
            config_dir=root / "src" / "nucleus_windows" / "host",
            secrets_dir=root / "src" / "secrets",
            machine_ssh_key=_program_data() / "ssh" / "ssh_host_ed25519_key",
            primary_ssh_key=_primary_ssh_key(document),
            sops=executable.sops(os.environ),
            gpg=executable.gpg(os.environ),
            ssh_keygen=executable.ssh_keygen(os.environ),
            prek=executable.prek(os.environ),
        )
    except (executable.ExecutableError, tooling.ToolingError) as error:
        raise _ApplyError(str(error)) from error


def _primary_ssh_key(document: Mapping[str, JSON]) -> Path:
    """Return the primary user's personal SSH key, or an empty path when unset."""
    primary = document.get("primaryUser")
    if not isinstance(primary, Mapping):
        return Path()
    body = cast("Mapping[str, JSON]", primary)
    name = body.get("name")
    home = body.get("homeDirectory")
    if not isinstance(name, str) or not isinstance(home, str):
        return Path()
    return Path(home) / ".ssh" / f"ssh_personal_{name}"


def _service(
    service: str,
    *arguments: str,
    report: stream.Report | None = None,
    stage: str = "apply",
    operation: str | None = None,
) -> None:
    """Converge one service step, failing the apply when it does not answer zero.

    ``operation`` overrides the argv text the summary shows. The post-apply entry
    passes an empty one, because its name already is the phase.

    Raises:
        _ApplyError: When the step reported a non-zero status.
    """
    argv = (service, *arguments)
    described = shlex.join(argv) if operation is None else operation
    try:
        status = service_entries.run(argv, report=report, stage=stage)
    except process.CommandFailed as error:
        completed = error.completed
        raise _ApplyError(
            str(error),
            step=service,
            operation=shlex.join(completed.argv),
            status=completed.returncode,
            completed=completed,
        ) from error
    if status != 0:
        raise _ApplyError(
            f"{service} failed with status {status}",
            step=service,
            operation=described,
            status=status,
        )


def _prepend_path(directory: str) -> None:
    """Put ``directory`` first on this session's ``PATH`` unless it is already on it."""
    current = os.environ.get("PATH", "")
    if directory.casefold() in current.casefold():
        return
    os.environ["PATH"] = f"{directory}{os.pathsep}{current}" if current else directory


def _environment(name: str) -> str:
    """Return the environment variable ``name``, refusing to invent a value."""
    value = os.environ.get(name, "")
    if not value.strip():
        raise _ApplyError(f"{name} is unset, the Windows apply needs it")
    return value


def _program_data() -> Path:
    """Return the machine-wide program data directory."""
    return Path(_environment("PROGRAMDATA"))


def _enabled(value: bool) -> str:
    """Return the lowercase boolean a step's ``--enabled`` flag takes."""
    return "true" if value else "false"


def _emit(message: str, level: Level | None) -> None:
    """Write one console line under this command's label."""
    output.emit(
        _COMMAND,
        message,
        level=level,
        palette=output.palette(),
        stdout=sys.stdout,
        stderr=sys.stderr,
    )
