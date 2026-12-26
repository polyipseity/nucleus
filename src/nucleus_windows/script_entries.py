"""The four entry points a scheduled task or service runs.

Each is an entry point rather than a library: ``camilladsp_autoconfig_main``
supervises the audio processor, ``camilladsp_heartbeat_run_main`` sends the
heartbeat's two streams to two files, ``litellm_run_main`` publishes the AI key
set and starts the gateway, and ``replica_sync_task_action_main`` runs the daily
sync. The task action and the service image path name these functions through
:func:`handover_arguments`.

Each function takes its declared arguments, runs its child processes, and
answers a documented exit status. The status matters, because these are what a
task scheduler records: the CamillaDSP supervisor answers 0 even when
camilladsp failed, and so do both wrappers, while the replica-sync action does
forward the sync's status.

The Windows-only side effects stay behind :func:`_enrol_in_job` and
:func:`_publish_environment`: the job object that kills camilladsp with this
process is a Windows kernel API, and the key files live below ``%ProgramData%``.
"""

import ctypes
import os
import shutil
import sys
from collections.abc import Callable, Generator, Mapping, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import TextIO, cast

from nucleus import Invocation
from nucleus.core import jsonio, process, stream
from nucleus.core.jsonio import JSON

"""Public API of this module."""
__all__ = (
    "camilladsp_autoconfig_arguments",
    "camilladsp_autoconfig_main",
    "camilladsp_heartbeat_arguments",
    "camilladsp_heartbeat_run_main",
    "handover_arguments",
    "litellm_arguments",
    "litellm_run_main",
    "main",
    "replica_sync_task_action_main",
)

"""The supervisor's entry point, as the task action names it."""
_AUTOCONFIG_PROGRAM = "camilladsp-autoconfig"

"""The heartbeat wrapper's label for a caller that supplied the wrong arguments."""
_HEARTBEAT_PROGRAM = "camilladsp-heartbeat"

"""The gateway wrapper's label for a caller that supplied the wrong arguments."""
_LITELLM_PROGRAM = "litellm"

"""The module a task action names when it hands over to this one."""
_MODULE = "nucleus_windows.script_entries"

"""The handover a task action and a service image path dot-source, inside the checkout."""
_HANDOVER = Path("src") / "nucleus_utils" / "shell" / "python-handover.ps1"

"""The log level the gateway wrapper pins for its child."""
_LITELLM_LOG = "WARNING"

"""The job-object flag that kills every member when the last handle closes."""
_KILL_ON_JOB_CLOSE = 0x2000

"""The information class carrying the job-object limits structure."""
_JOB_OBJECT_EXTENDED_LIMIT_INFORMATION = 9

"""The byte width of the limits structure a 64-bit Windows kernel expects."""
_JOB_OBJECT_LIMITS_BYTES = 144

"""The offset of ``BasicLimitInformation.LimitFlags`` in that structure."""
_JOB_OBJECT_LIMIT_FLAGS_OFFSET = 16

"""The installed binary the replica-sync action prefers when it resolves."""
_REPLICA_COMMAND = "nucleus"

"""The command the checkout fallback runs when ``nucleus`` does not resolve."""
_REPLICA_FALLBACK = ("-m", "nucleus_cloud", "sync")

"""The supervisor's parameters, in the order the entry point accepts them."""
_AUTOCONFIG_PARAMETERS = ("CamillaDSPBin", "Port", "LogFile", "StateFile")

"""The one parameter the supervisor accepts as an integer, whose value must parse."""
_AUTOCONFIG_INTEGER_PARAMETER = "Port"

"""The heartbeat wrapper's values, in the order it takes them."""
_HEARTBEAT_VALUES = ("repo root", "port", "config file", "stdout log", "stderr log")

"""The gateway wrapper's values, in the order it takes them."""
_LITELLM_VALUES = (
    "binary",
    "config link",
    "port",
    "host",
    "stdout log",
    "stderr log",
    "key specs",
    "redis host",
    "redis port",
)


def camilladsp_autoconfig_main(
    argv: Sequence[str],
    *,
    report: stream.Report | None = None,
    stage: str = "post-apply",
) -> int:
    """Supervise ``camilladsp`` until it exits and answer the supervisor's status.

    The four parameters are ``-CamillaDSPBin``, ``-Port``, ``-LogFile``, and
    ``-StateFile``, all mandatory, bindable positionally as well as by name. The
    child runs with the websocket server and no config, because pushing the
    config is the heartbeat's job: a second writer would tear the audio graph
    down at boot.

    The answer is 0 even when camilladsp fails, and 1 when the supervisor itself
    failed to start it. The job object around the child is what keeps
    camilladsp from outliving this wrapper.
    """
    bound = _parameters(argv, _AUTOCONFIG_PARAMETERS)
    if bound is None:
        return 1
    binary, port, log_file, state_file = bound
    Path(state_file).parent.mkdir(parents=True, exist_ok=True)
    _enrol_in_job()
    try:
        stream.run(
            (
                binary,
                "-p",
                port,
                "--statefile",
                state_file,
                "-w",
                "--no_config",
                "-o",
                log_file,
            ),
            display=stream.Display.LIVE,
            label=_AUTOCONFIG_PROGRAM,
            # WHY inherited console: the processor is a long-lived child of the
            # task scheduler whose own streams are the task's, and capturing them
            # here would only forward the same lines back.
            stdio=stream.Stdio.INHERIT,
            check=False,
            report=report,
            stage=stage,
        )
    except OSError:
        return 1
    return 0


def camilladsp_heartbeat_run_main(
    argv: Sequence[str],
    *,
    report: stream.Report | None = None,
    stage: str = "post-apply",
) -> int:
    """Run the heartbeat with its two streams appended to their own files.

    The five values are the checkout root, the port, the config file, the
    stdout log, and the stderr log, which are the tokens the task action passes.
    Splitting the streams is the wrapper's whole purpose: a task action cannot
    redirect a process's streams, so without it heartbeat failures leave no
    trace on Windows. The pair stays
    two files, because the house default is the ``stdout.log``/``stderr.log``
    shape and the capture setting never chooses a destination shape.

    The heartbeat itself stays the ``nucleus svc`` daemon behind the handover.

    The answer is 0 whatever the heartbeat exited with.
    """
    if len(argv) != len(_HEARTBEAT_VALUES):
        return _wrong_argument_count(_HEARTBEAT_PROGRAM, _HEARTBEAT_VALUES)
    repo_root, port, config_file, stdout_log, stderr_log = argv
    with _appending(stdout_log, stderr_log) as (out, err):
        stream.run(
            (
                process.executable("pwsh"),
                *handover_arguments(
                    "svc",
                    "nucleus_svc",
                    Path(repo_root),
                    (
                        "daemon",
                        "camilladsp-heartbeat",
                        "--port",
                        port,
                        "--config",
                        config_file,
                    ),
                ),
            ),
            display=stream.Display.LIVE,
            label=_HEARTBEAT_PROGRAM,
            out=out,
            err=err,
            check=False,
            report=report,
            stage=stage,
        )
    return 0


def litellm_run_main(
    argv: Sequence[str],
    *,
    report: stream.Report | None = None,
    stage: str = "post-apply",
) -> int:
    """Publish the AI key set into the gateway's environment and start it.

    The seven values are the binary, the config link, the port, the host, the
    stdout log, the stderr log, and the key specs as one JSON array of
    ``{"file": ..., "env": ...}`` objects, which are the tokens the task action
    passes. The files are joined as bare
    names below ``%ProgramData%\\nucleus\\secrets``: ``Join-Path`` does not treat
    an absolute child as absolute, so a full path here would match nothing.

    The gateway inherits this process's environment with the published values
    folded in. A key file that is absent publishes nothing rather than failing.
    The answer is
    0 whatever the gateway exited with.
    """
    if len(argv) != len(_LITELLM_VALUES):
        return _wrong_argument_count(_LITELLM_PROGRAM, _LITELLM_VALUES)
    binary, config_link, port, host, stdout_log, stderr_log, key_specs = argv[:7]
    redis_host, redis_port = argv[7], argv[8]
    environment = dict(os.environ)
    _publish_environment(environment, _key_specs(key_specs), redis_host, redis_port)
    with _appending(stdout_log, stderr_log) as (out, err):
        stream.run(
            (
                binary,
                "--config",
                config_link,
                "--port",
                port,
                "--host",
                host,
                "--drop_params",
            ),
            display=stream.Display.LIVE,
            label=_LITELLM_PROGRAM,
            out=out,
            err=err,
            env=environment,
            check=False,
            report=report,
            stage=stage,
        )
    return 0


def replica_sync_task_action_main(
    argv: Sequence[str],
    *,
    report: stream.Report | None = None,
    stage: str = "post-apply",
) -> int:
    """Run the daily replica sync and answer the status the sync exited with.

    The action takes no arguments, so ``argv`` is ignored. ``nucleus cloud`` wins
    when it resolves; otherwise the module runs directly, which is the same
    command the wrapper resolves to. This is the one entry point that forwards
    its child's status.
    """
    del argv
    arguments = (
        (_REPLICA_COMMAND, "cloud", "sync")
        if _replica_command_available()
        else (_sys_executable(), *_REPLICA_FALLBACK)
    )
    return stream.run(
        arguments,
        display=stream.Display.LIVE,
        label=_REPLICA_COMMAND,
        check=False,
        report=report,
        stage=stage,
    ).returncode


def handover_arguments(
    application: str,
    module: str,
    repo_root: Path,
    values: Sequence[str],
) -> tuple[str, ...]:
    """Return the ``pwsh`` arguments that run one entry point from the checkout.

    The same words a task action stores as its argument string and a service
    image path spells after ``pwsh.exe``. ``-Command`` takes everything after it
    as one command, so a caller that needs the single string joins these with a
    space and gets the command back unchanged.

    ``application`` is the word the handover reports and ``module`` the package
    that owns its ``main``; ``values`` reach that ``main`` verbatim, so a caller
    passes the position the entry point declared, not a PowerShell parameter.
    """
    arguments = ",".join(_quoted(value) for value in values)
    command = (
        f". {_quoted(str(repo_root / _HANDOVER))}; "
        f"Invoke-NucleusPythonHandover -Command {_quoted(application)} "
        f"-Module {_quoted(module)} -RepoRoot {_quoted(str(repo_root))} "
        f"-Arguments @({arguments})"
    )
    return ("-NoLogo", "-ExecutionPolicy", "Bypass", "-Command", command)


def camilladsp_autoconfig_arguments(
    repo_root: Path,
    *,
    binary: Path,
    port: int,
    log_file: Path,
    state_file: Path,
) -> str:
    """Return the task argument that supervises one camilladsp binary.

    The four values keep the order the entry point declared, which is the order
    the task action passes them in.
    """
    return _command_line(
        handover_arguments(
            _AUTOCONFIG_PROGRAM,
            _MODULE,
            repo_root,
            (
                "-CamillaDSPBin",
                str(binary),
                "-Port",
                str(port),
                "-LogFile",
                str(log_file),
                "-StateFile",
                str(state_file),
            ),
        )
    )


def camilladsp_heartbeat_arguments(
    repo_root: Path,
    *,
    port: int,
    config_file: Path,
    stdout_log: Path,
    stderr_log: Path,
) -> str:
    """Return the task argument that runs the heartbeat with its two streams split."""
    return _command_line(
        handover_arguments(
            _HEARTBEAT_PROGRAM,
            _MODULE,
            repo_root,
            (
                str(repo_root),
                str(port),
                str(config_file),
                str(stdout_log),
                str(stderr_log),
            ),
        )
    )


def litellm_arguments(
    repo_root: Path,
    *,
    binary: str,
    config_link: Path,
    port: int,
    host: str,
    stdout_log: Path,
    stderr_log: Path,
    key_specs: str,
    redis: tuple[str, int],
) -> str:
    """Return the service image path that starts the gateway on this host.

    ``key_specs`` is the JSON array the wrapper reads, so the key file names
    never become PowerShell code.
    """
    return _command_line(
        handover_arguments(
            _LITELLM_PROGRAM,
            _MODULE,
            repo_root,
            (
                binary,
                str(config_link),
                str(port),
                host,
                str(stdout_log),
                str(stderr_log),
                key_specs,
                redis[0],
                str(redis[1]),
            ),
        )
    )


def _command_line(arguments: tuple[str, ...]) -> str:
    """Return the single argument string a task action or image path stores.

    Only the command is quoted, so a checkout path with a space survives the
    command line the scheduler rebuilds, while the fixed flags stay bare.
    """
    return " ".join((*arguments[:-1], f'"{arguments[-1]}"'))


def _quoted(value: str) -> str:
    """Return ``value`` as a PowerShell single-quoted string, doubling its quotes."""
    return "'" + value.replace("'", "''") + "'"


def main(invocation: Invocation) -> int:
    """Run the entry point ``invocation.command`` names and answer its status.

    The handover imports this function and calls it with the command word the
    task action passed, so one ``-Module`` covers every entry point.
    """
    target = _ENTRY_POINTS.get(invocation.command)
    if target is None:
        sys.stderr.write(f"unknown entry point: {invocation.command}\n")
        return 2
    return target(invocation.args)


"""The entry points the handover names, keyed by the word its ``-Command`` carries."""
_ENTRY_POINTS: Mapping[str, Callable[[Sequence[str]], int]] = {
    _AUTOCONFIG_PROGRAM: camilladsp_autoconfig_main,
    _HEARTBEAT_PROGRAM: camilladsp_heartbeat_run_main,
    _LITELLM_PROGRAM: litellm_run_main,
}


def _parameters(argv: Sequence[str], names: tuple[str, ...]) -> tuple[str, ...] | None:
    """Bind ``argv`` to ``names`` and return the values in declaration order.

    A ``-Name value`` pair, or a bare value filling the first name still empty,
    is accepted, which is how the task action passes these values. ``None``
    means the caller supplied something the declaration cannot bind, and the
    report is already written.
    """
    declared = {name.lower(): name for name in names}
    values: dict[str, str] = {}
    pending: str | None = None
    for token in argv:
        if pending is not None and not _is_parameter(token):
            if not _accepts(token, pending):
                return None
            values[pending] = token
            pending = None
            continue
        if _is_parameter(token):
            if pending is not None:
                # WHY: a token that starts another parameter cannot be the value
                # of the previous one, and the report names that previous one.
                sys.stderr.write(
                    f"{_AUTOCONFIG_PROGRAM}: Missing an argument for parameter "
                    f"'{pending}'.\n"
                )
                return None
            name = declared.get(token[1:].lower())
            if name is None:
                sys.stderr.write(
                    f"{_AUTOCONFIG_PROGRAM}: A parameter cannot be found that "
                    f"matches parameter name '{token[1:]}'.\n"
                )
                return None
            if name in values:
                sys.stderr.write(
                    f"{_AUTOCONFIG_PROGRAM}: Cannot bind parameter because parameter "
                    f"'{name}' is specified more than once.\n"
                )
                return None
            pending = name
            continue
        positional = next((name for name in names if name not in values), None)
        if positional is None:
            sys.stderr.write(
                f"{_AUTOCONFIG_PROGRAM}: A positional parameter cannot be found "
                f"that accepts argument '{token}'.\n"
            )
            return None
        if not _accepts(token, positional):
            return None
        values[positional] = token
    if pending is not None:
        sys.stderr.write(
            f"{_AUTOCONFIG_PROGRAM}: Missing an argument for parameter '{pending}'.\n"
        )
        return None
    missing = [name for name in names if name not in values]
    if missing:
        sys.stderr.write(
            f"{_AUTOCONFIG_PROGRAM}: Cannot process command because of one or more "
            f"missing mandatory parameters: {' '.join(missing)}.\n"
        )
        return None
    return tuple(values[name] for name in names)


def _accepts(token: str, name: str) -> bool:
    """Return whether ``token`` binds to parameter ``name``, reporting the type it did not.

    ``[int]`` is the supervisor's only typed parameter, so a value it cannot
    parse fails the binding.
    """
    if name != _AUTOCONFIG_INTEGER_PARAMETER:
        return True
    try:
        int(token)
    except ValueError:
        sys.stderr.write(
            f'{_AUTOCONFIG_PROGRAM}: Cannot convert value "{token}" to type '
            f'"System.Int32". Error: "The input string \'{token}\' was not in a '
            'correct format."\n'
        )
        return False
    return True


def _is_parameter(token: str) -> bool:
    """Return whether ``token`` opens a named parameter rather than a value."""
    return token.startswith("-") and len(token) > 1


def _wrong_argument_count(program: str, names: tuple[str, ...]) -> int:
    """Report the values a wrapper was given, since it takes them positionally."""
    sys.stderr.write(
        f"{program}: expected {len(names)} values ({', '.join(names)}), "
        f"got a different number.\n"
    )
    return 1


@contextmanager
def _appending(stdout_log: str, stderr_log: str) -> Generator[tuple[TextIO, TextIO]]:
    """Open the two log files for appending."""
    # WHY: appending rather than truncating is the wrapper's whole contract, so
    # a restart of the task keeps the history the previous run wrote.
    with (
        Path(stdout_log).open("a", encoding="utf-8") as out,
        Path(stderr_log).open("a", encoding="utf-8") as err,
    ):
        yield out, err


def _key_specs(text: str) -> Sequence[Mapping[str, JSON]]:
    """Parse the key-spec JSON array, answering an empty list for anything else."""
    try:
        document = jsonio.loads(text)
    except ValueError:
        return ()
    if not isinstance(document, list):
        return ()
    specs: list[Mapping[str, JSON]] = []
    for entry in document:
        if isinstance(entry, Mapping):
            # WHY: narrowing the recursive ``JSON`` alias drops the type arguments
            # of its ``Mapping`` member, so restore what ``isinstance`` proved.
            specs.append(cast("Mapping[str, JSON]", entry))
    return specs


def _publish_environment(
    environment: dict[str, str],
    key_specs: Sequence[Mapping[str, JSON]],
    redis_host: str,
    redis_port: str,
) -> None:
    """Publish each present key file and the gateway settings into ``environment``.

    The gateway log level and the two Redis values are published first, so a key
    file that names one of them and comes later still wins. The Redis endpoint is
    the one the apply resolved, never
    whatever this process happens to inherit.
    """
    # WHY: this is the secrets direct read the service needs before it starts the
    # gateway, and the key files live below the Windows SYSTEM root, so the read
    # stays behind this one function.
    environment["LITELLM_LOG"] = _LITELLM_LOG
    environment["REDIS_HOST"] = redis_host
    environment["REDIS_PORT"] = redis_port
    secrets_dir = _secrets_directory()
    for spec in key_specs:
        name = spec.get("file")
        variable = spec.get("env")
        if not isinstance(name, str) or not isinstance(variable, str):
            continue
        key_path = secrets_dir / name
        if key_path.is_file():
            environment[variable] = key_path.read_text(encoding="utf-8").strip()


def _secrets_directory() -> Path:
    """Return ``%ProgramData%\\nucleus\\secrets``, failing where ``Join-Path`` failed."""
    program_data = os.environ.get("ProgramData")
    if not bool(program_data):
        raise OSError("Cannot bind argument to parameter 'Path' because it is null.")
    return Path(program_data) / "nucleus" / "secrets"


def _enrol_in_job() -> None:
    """Place this wrapper in a kill-on-close job object so its children die with it."""
    # WHY: a Windows job object is the only way to guarantee the audio processor
    # does not outlive its supervisor, and no other kernel API stands in for it,
    # so a host without it performs nothing rather than emulating one.
    if sys.platform != "win32":
        return
    kernel32 = ctypes.windll.kernel32  # ty: ignore[possibly-missing-attribute] - Windows-only ctypes attribute
    create_job = kernel32.CreateJobObjectW
    create_job.restype = ctypes.c_void_p
    create_job.argtypes = (ctypes.c_void_p, ctypes.c_wchar_p)
    set_information = kernel32.SetInformationJobObject
    set_information.restype = ctypes.c_int
    set_information.argtypes = (
        ctypes.c_void_p,
        ctypes.c_int,
        ctypes.c_void_p,
        ctypes.c_uint,
    )
    assign_process = kernel32.AssignProcessToJobObject
    assign_process.restype = ctypes.c_int
    assign_process.argtypes = (ctypes.c_void_p, ctypes.c_void_p)
    get_current_process = kernel32.GetCurrentProcess
    get_current_process.restype = ctypes.c_void_p
    get_current_process.argtypes = ()
    close_handle = kernel32.CloseHandle
    close_handle.restype = ctypes.c_int
    close_handle.argtypes = (ctypes.c_void_p,)
    job = create_job(None, None)
    if not job:
        return
    limits = ctypes.create_string_buffer(_JOB_OBJECT_LIMITS_BYTES)
    flag = _KILL_ON_JOB_CLOSE.to_bytes(4, sys.byteorder)
    limits[_JOB_OBJECT_LIMIT_FLAGS_OFFSET : _JOB_OBJECT_LIMIT_FLAGS_OFFSET + 4] = flag
    configured = set_information(
        job,
        _JOB_OBJECT_EXTENDED_LIMIT_INFORMATION,
        ctypes.cast(limits, ctypes.c_void_p),
        _JOB_OBJECT_LIMITS_BYTES,
    )
    # WHY the current process: the stream runner does not expose the child
    # handle, and a job assigned before the spawn covers every child it starts
    # until this wrapper exits, closing the last handle.
    if not configured or not assign_process(job, get_current_process()):
        close_handle(job)


def _replica_command_available() -> bool:
    """Return whether the installed ``nucleus`` binary resolves, as ``Get-Command`` asked."""
    return shutil.which(_REPLICA_COMMAND) is not None


def _sys_executable() -> str:
    """Return the interpreter running this module, for the fallback branch."""
    return sys.executable
