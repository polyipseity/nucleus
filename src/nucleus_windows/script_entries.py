"""The four PowerShell scripts a scheduled task or service runs, as entry points.

Each original lives in ``src/platforms/Windows/modules/scripts`` and is an entry
point rather than a library: ``CamillaDSP-autoconfig.ps1`` supervises the audio
processor, ``CamillaDSP-heartbeat-run.ps1`` sends the heartbeat's two streams to
two files, ``LiteLLM-run.ps1`` publishes the AI key set and starts the gateway,
and ``ReplicaSync-task-action.ps1`` runs the daily replica sync.

Every function keeps the original's contract: the same arguments, the same child
processes, and the same exit status. The status matters, because these are what
a task scheduler records, and three of the four originals ended without
``exit $LASTEXITCODE``: the CamillaDSP supervisor answers 0 even when camilladsp
failed, and so do both generated wrappers, while the replica-sync action does
forward the sync's status.

The Windows-only side effects stay behind :func:`_enrol_in_job` and
:func:`_publish_environment`: the job object that kills camilladsp with this
process is a Windows kernel API, and the key files live below ``%ProgramData%``.
"""

import ctypes
import os
import shutil
import subprocess
import sys
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import TextIO, cast

from nucleus.core import jsonio, process
from nucleus.core.jsonio import JSON

"""Public API of this module."""
__all__ = (
    "camilladsp_autoconfig_main",
    "camilladsp_heartbeat_run_main",
    "litellm_run_main",
    "replica_sync_task_action_main",
)

"""The supervisor's label, as the PowerShell host prefixed its binding failures."""
_AUTOCONFIG_PROGRAM = "CamillaDSP-autoconfig.ps1"

"""The heartbeat wrapper's label for a caller that supplied the wrong arguments."""
_HEARTBEAT_PROGRAM = "CamillaDSP-heartbeat-run.ps1"

"""The gateway wrapper's label for a caller that supplied the wrong arguments."""
_LITELLM_PROGRAM = "LiteLLM-run.ps1"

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

"""The command the replica-sync action prefers when it is installed."""
_REPLICA_COMMAND = "nucleus-cloud"

"""The checkout script the replica-sync action falls back to, below the repo root."""
_REPLICA_SCRIPT = ("scripts", "cloud.ps1")

"""The supervisor's parameters, in the order ``param()`` declared them."""
_AUTOCONFIG_PARAMETERS = ("CamillaDSPBin", "Port", "LogFile", "StateFile")

"""The one parameter the supervisor declared as ``[int]``, whose value must parse."""
_AUTOCONFIG_INTEGER_PARAMETER = "Port"

"""The heartbeat wrapper's values, in the order the generator wrote them."""
_HEARTBEAT_VALUES = ("script", "port", "config file", "stdout log", "stderr log")

"""The gateway wrapper's values, in the order the generator wrote them."""
_LITELLM_VALUES = (
    "binary",
    "config link",
    "port",
    "host",
    "stdout log",
    "stderr log",
    "key specs",
)


def camilladsp_autoconfig_main(argv: Sequence[str]) -> int:
    """Supervise ``camilladsp`` until it exits and answer the supervisor's status.

    The four parameters are ``-CamillaDSPBin``, ``-Port``, ``-LogFile``, and
    ``-StateFile``, all mandatory, bindable positionally as well as by name. The
    child runs with the websocket server and no config, because pushing the
    config is the heartbeat's job: a second writer would tear the audio graph
    down at boot, which is what happened while this wrapper pushed one too.

    The answer is 0 even when camilladsp fails, and 1 when the supervisor itself
    failed to start it, which is what the scheduled task observed. The job
    object around the child is what keeps camilladsp from outliving this
    wrapper.
    """
    bound = _parameters(argv, _AUTOCONFIG_PARAMETERS)
    if bound is None:
        return 1
    binary, port, log_file, state_file = bound
    Path(state_file).parent.mkdir(parents=True, exist_ok=True)
    try:
        child = subprocess.Popen(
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
            )
        )
    except OSError:
        return 1
    _enrol_in_job(child)
    child.wait()
    return 0


def camilladsp_heartbeat_run_main(argv: Sequence[str]) -> int:
    """Run the heartbeat with its two streams appended to their own files.

    The five values are the heartbeat script, the port, the config file, the
    stdout log, and the stderr log, which are the tokens the service sync
    replaced before writing the wrapper to disk. Splitting the streams is the
    wrapper's whole purpose: a task action cannot redirect a process's streams,
    so without it heartbeat failures left no trace on Windows. The pair stays
    two files, because the house default is the ``stdout.log``/``stderr.log``
    shape and the capture setting never chooses a destination shape.

    The answer is 0 whatever the heartbeat exited with, since the original's
    last statement was the child invocation itself.
    """
    if len(argv) != len(_HEARTBEAT_VALUES):
        return _wrong_argument_count(_HEARTBEAT_PROGRAM, _HEARTBEAT_VALUES)
    script, port, config_file, stdout_log, stderr_log = argv
    with _appending(stdout_log, stderr_log) as (out, err):
        child = subprocess.Popen(
            (
                process.executable("pwsh"),
                "-NoLogo",
                "-NoProfile",
                "-ExecutionPolicy",
                "Bypass",
                "-File",
                script,
                "-Port",
                port,
                "-ConfigFile",
                config_file,
            ),
            stdout=out,
            stderr=err,
        )
        child.wait()
    return 0


def litellm_run_main(argv: Sequence[str]) -> int:
    """Publish the AI key set into the gateway's environment and start it.

    The seven values are the binary, the config link, the port, the host, the
    stdout log, the stderr log, and the key specs as one JSON array of
    ``{"file": ..., "env": ...}`` objects, which are the tokens the service sync
    replaced before writing the wrapper to disk. The files are joined as bare
    names below ``%ProgramData%\\nucleus\\secrets``: ``Join-Path`` does not treat
    an absolute child as absolute, so a full path here would match nothing.

    The gateway inherits this process's environment with the published values
    folded in, which is what the original's process-scope variables reached. A
    key file that is absent publishes nothing rather than failing. The answer is
    0 whatever the gateway exited with.
    """
    if len(argv) != len(_LITELLM_VALUES):
        return _wrong_argument_count(_LITELLM_PROGRAM, _LITELLM_VALUES)
    binary, config_link, port, host, stdout_log, stderr_log, key_specs = argv
    environment = dict(os.environ)
    _publish_environment(environment, _key_specs(key_specs))
    with _appending(stdout_log, stderr_log) as (out, err):
        child = subprocess.Popen(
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
            stdout=out,
            stderr=err,
            env=environment,
        )
        child.wait()
    return 0


def replica_sync_task_action_main(argv: Sequence[str]) -> int:
    """Run the daily replica sync and answer the status the sync exited with.

    The action takes no arguments, so ``argv`` is ignored, as the original's
    script block ignored the ones it was handed. ``nucleus-cloud`` wins when it
    resolves, and the checkout's ``scripts/cloud.ps1`` is the fallback; both
    receive the word ``sync``. This is the one entry point that forwards its
    child's status, because the original ended with ``exit $LASTEXITCODE``.
    """
    del argv
    arguments = (
        (_REPLICA_COMMAND, "sync")
        if _replica_command_available()
        else (str(_repository_root().joinpath(*_REPLICA_SCRIPT)), "sync")
    )
    return process.run(arguments, check=False).returncode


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
                # WHY: ``param()`` refuses a token that starts another parameter as
                # the value of the previous one, and names that previous one.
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

    ``[int]`` was the supervisor's only typed parameter, so a value it cannot
    parse fails the binding the way the host's type conversion did.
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
def _appending(stdout_log: str, stderr_log: str) -> Iterator[tuple[TextIO, TextIO]]:
    """Open the two log files for appending, which is what ``1>>`` and ``2>>`` did."""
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
    environment: dict[str, str], key_specs: Sequence[Mapping[str, JSON]]
) -> None:
    """Publish each present key file and the gateway settings into ``environment``.

    The gateway log level and the two Redis values are published first, so a key
    file that names one of them and comes later still wins, as the original's
    ordering produced.
    """
    # WHY: this is the secrets direct read the service needs before it starts the
    # gateway, and the key files live below the Windows SYSTEM root, so the read
    # stays behind this one function.
    environment["LITELLM_LOG"] = _LITELLM_LOG
    environment["REDIS_HOST"] = os.environ.get("REDIS_HOST", "127.0.0.1")
    environment["REDIS_PORT"] = os.environ.get("REDIS_PORT", "6379")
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
    if not program_data:
        raise OSError("Cannot bind argument to parameter 'Path' because it is null.")
    return Path(program_data) / "nucleus" / "secrets"


def _enrol_in_job(child: subprocess.Popen[bytes]) -> None:
    """Place ``child`` in a kill-on-close job object so it dies with this process."""
    # WHY: a Windows job object is the only way to guarantee the audio processor
    # does not outlive its supervisor, and no other kernel API stands in for it,
    # so a host without it performs nothing rather than emulating one.
    if sys.platform != "win32":
        return
    kernel32 = getattr(ctypes, "windll").kernel32
    job = kernel32.CreateJobObjectW(None, None)
    if not job:
        return
    limits = ctypes.create_string_buffer(_JOB_OBJECT_LIMITS_BYTES)
    flag = _KILL_ON_JOB_CLOSE.to_bytes(4, sys.byteorder)
    limits[_JOB_OBJECT_LIMIT_FLAGS_OFFSET : _JOB_OBJECT_LIMIT_FLAGS_OFFSET + 4] = flag
    configured = kernel32.SetInformationJobObject(
        job,
        _JOB_OBJECT_EXTENDED_LIMIT_INFORMATION,
        limits,
        _JOB_OBJECT_LIMITS_BYTES,
    )
    handle = getattr(child, "_handle")
    if not configured or not kernel32.AssignProcessToJobObject(job, handle):
        kernel32.CloseHandle(job)


def _replica_command_available() -> bool:
    """Return whether ``nucleus-cloud`` resolves, as ``Get-Command`` asked."""
    return shutil.which(_REPLICA_COMMAND) is not None


def _repository_root() -> Path:
    """Return the checkout holding the fallback sync script."""
    override = os.environ.get("NUCLEUS_REPO_ROOT")
    return Path(override) if override else Path(__file__).resolve().parents[2]
