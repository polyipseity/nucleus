"""Converge the per-user Windows services that run as scheduled tasks.

Every Windows scheduling primitive arrives as an injected :class:`Tasks`, so the
decisions here stay testable off Windows; the caller supplies the live one.
Disabling a service removes its task, because the DSC document has no
disable-and-remove toggle. Enabling either registers the task or, for a service
whose registration is delegated to DSC, reports the binary it found.
"""

import json
import sys
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol, cast

from nucleus.core import output, stream
from nucleus_windows import script_entries

"""Public API of this module."""
__all__ = (
    "Tasks",
    "camilladsp_gui_service",
    "camilladsp_heartbeat_service",
    "camilladsp_service",
    "discord_music_rpc",
    "port_from_services",
)

"""The task name each converged service registers under."""
_TASK_NAMES = {
    "camilladsp": "NucleusCamillaDSP",
    "camilladsp-gui": "NucleusCamillaGUI",
    "camilladsp-heartbeat": "NucleusCamillaDSPHeartbeat",
    "discord-music-rpc": "NucleusDiscordMusicRPC",
}

"""The port services.json names when it declares no WebSocket port."""
_DEFAULT_PORT = 1234


class Tasks(Protocol):
    """The four scheduling operations, injected so no test needs Windows."""

    def existing(
        self, name: str, *, report: stream.Report | None = None, stage: str = "rebuild"
    ) -> TaskState | None:
        """Return the live task's state, or ``None`` when it is not registered."""
        ...

    def unregister(
        self, name: str, *, report: stream.Report | None = None, stage: str = "rebuild"
    ) -> None:
        """Remove a registered task."""
        ...

    def register(
        self,
        name: str,
        execute: str,
        argument: str,
        *,
        report: stream.Report | None = None,
        stage: str = "rebuild",
    ) -> None:
        """Register a task under a name, with an execute path and its argument."""
        ...

    def restart(
        self, name: str, *, report: stream.Report | None = None, stage: str = "rebuild"
    ) -> None:
        """Restart a task that was running before it was re-registered."""
        ...


@dataclass(frozen=True, slots=True)
class TaskState:
    """The part of a live task's state a convergence decision reads."""

    running: bool
    """Whether the task had a live instance when it was inspected."""


def camilladsp_service(
    *,
    enabled: bool,
    tasks: Tasks,
    home: Path,
    port: int,
    log_file: Path,
    state_file: Path,
    repo_root: Path,
    report: stream.Report | None = None,
    stage: str = "rebuild",
) -> None:
    """Register or remove the camilladsp supervisor task.

    The supervisor never pushes a config: the heartbeat is the only writer of
    the audio graph, so pushing here too would race it at logon. Every value the
    entry point declares is Mandatory, so the action has to pass all four or the
    task registers and then fails at logon.
    """
    name = _TASK_NAMES["camilladsp"]
    if not enabled:
        _remove(tasks, name, "camilladsp", report=report, stage=stage)
        return
    binary = home / ".local" / "bin" / "camilladsp.exe"
    if not binary.is_file():
        _say("camilladsp", f"binary not found at {binary}; run the setup first")
        return
    state_file.parent.mkdir(parents=True, exist_ok=True)
    argument = script_entries.camilladsp_autoconfig_arguments(
        repo_root,
        binary=binary,
        port=port,
        log_file=log_file,
        state_file=state_file,
    )
    _register(
        tasks,
        name,
        "camilladsp",
        execute="pwsh.exe",
        argument=argument,
        report=report,
        stage=stage,
    )


def camilladsp_gui_service(
    *,
    enabled: bool,
    tasks: Tasks,
    home: Path,
    report: stream.Report | None = None,
    stage: str = "rebuild",
) -> None:
    """Register or remove the CamillaGUI backend task.

    Registration belongs to the DSC document, so enabling only confirms the
    binary is present and says where the task comes from.
    """
    name = _TASK_NAMES["camilladsp-gui"]
    if not enabled:
        _remove(tasks, name, "camillagui-backend", report=report, stage=stage)
        return
    binary = home / ".local" / "bin" / "camillagui_backend" / "camillagui_backend.exe"
    if not binary.is_file():
        _say(
            "camillagui-backend",
            f"binary not found at {binary}; run the setup first",
        )
        return
    _say("camillagui-backend", "task registration delegated to DSC")


def camilladsp_heartbeat_service(
    *,
    enabled: bool,
    tasks: Tasks,
    repo_root: Path,
    port: int,
    config_file: Path,
    stdout_log: Path,
    stderr_log: Path,
    report: stream.Report | None = None,
    stage: str = "rebuild",
) -> None:
    """Register or remove the heartbeat task that splits its two streams.

    A scheduled task cannot redirect a child's streams, so the task runs the
    heartbeat entry point, which writes ``stdout.log`` and ``stderr.log`` apart.
    """
    name = _TASK_NAMES["camilladsp-heartbeat"]
    if not enabled:
        _remove(tasks, name, "camilladsp-heartbeat", report=report, stage=stage)
        return
    argument = script_entries.camilladsp_heartbeat_arguments(
        repo_root,
        port=port,
        config_file=config_file,
        stdout_log=stdout_log,
        stderr_log=stderr_log,
    )
    _register(
        tasks,
        name,
        "camilladsp-heartbeat",
        execute="pwsh.exe",
        argument=argument,
        report=report,
        stage=stage,
    )


def discord_music_rpc(
    *,
    enabled: bool,
    tasks: Tasks,
    deploy: Callable[[], None],
    on_path: Callable[[str], bool],
    report: stream.Report | None = None,
    stage: str = "rebuild",
) -> None:
    """Register or remove the Discord Music RPC task and link its config.

    The app reads the upstream ``config.yaml`` while the repository file is
    ``config.yml``, so the deployed name is not the source name.
    """
    name = _TASK_NAMES["discord-music-rpc"]
    if not enabled:
        _remove(tasks, name, "discord-music-rpc", report=report, stage=stage)
        return
    deploy()
    if not on_path("discord-music-rpc"):
        _say(
            "discord-music-rpc",
            "binary not found in PATH; run an apply to converge the uv install",
        )
        return
    _say("discord-music-rpc", "task registration delegated to DSC")


def _remove(
    tasks: Tasks,
    name: str,
    command: str,
    *,
    report: stream.Report | None = None,
    stage: str = "rebuild",
) -> None:
    """Unregister ``name`` when it exists, reporting under ``command``."""
    if tasks.existing(name, report=report, stage=stage) is None:
        return
    tasks.unregister(name, report=report, stage=stage)
    _say(command, f"removed scheduled task '{name}' (disabled)")


def _register(
    tasks: Tasks,
    name: str,
    command: str,
    *,
    execute: str,
    argument: str,
    report: stream.Report | None = None,
    stage: str = "rebuild",
) -> None:
    """Register ``name``, restarting it when it was already running.

    The restart closes the gap a re-registration opens: unregistering kills the
    live instance, and the fresh registration waits for the next logon trigger.
    """
    previous = tasks.existing(name, report=report, stage=stage)
    was_running = previous is not None and previous.running
    if previous is not None:
        tasks.unregister(name, report=report, stage=stage)
    tasks.register(name, execute, argument, report=report, stage=stage)
    _say(command, f"registered scheduled task '{name}'")
    if was_running:
        tasks.restart(name, report=report, stage=stage)
        _say(command, f"restarted running scheduled task '{name}'")


def _say(command: str, message: str) -> None:
    """Report one informational line under ``command``."""
    output.emit(
        command,
        message,
        level=output.Level.NOTICE,
        palette=output.palette(),
        stdout=sys.stdout,
        stderr=sys.stderr,
    )


def port_from_services(services_json: Path) -> int:
    """Return the declared CamillaDSP WebSocket port, or the default.

    A missing document or an undeclared port falls back to the default, because
    the task can run before the file is provisioned. A document or port that is
    present but malformed is a hard error rather than a silent default.

    Raises:
        TypeError: When the document or one of its objects is not an object.
        ValueError: When the declared port is not a valid TCP port.
    """
    if not services_json.is_file():
        return _DEFAULT_PORT
    document = json.loads(services_json.read_text())
    if not isinstance(document, Mapping):
        raise TypeError(f"{services_json} is not an object")
    camilladsp = _declared_object(document, "camilladsp", services_json)
    if camilladsp is None:
        return _DEFAULT_PORT
    network = _declared_object(camilladsp, "network", services_json)
    if network is None:
        return _DEFAULT_PORT
    websocket = _declared_object(network, "websocket", services_json)
    if websocket is None:
        return _DEFAULT_PORT
    if "port" not in websocket:
        return _DEFAULT_PORT
    port = websocket["port"]
    if isinstance(port, bool) or not isinstance(port, int) or not 0 < port <= 65535:
        raise ValueError(
            f"{services_json} declares a malformed camilladsp websocket port: {port!r}"
        )
    return port


def _declared_object(
    container: Mapping[str, object], key: str, services_json: Path
) -> Mapping[str, object] | None:
    """Return ``container[key]`` when it is an object, else ``None`` when absent.

    Raises:
        TypeError: When the key is present but its value is not an object.
    """
    value = container.get(key)
    if value is None:
        return None
    if not isinstance(value, Mapping):
        raise TypeError(
            f"{services_json} declares {key!r} as a non-object; expected an object"
        )
    return cast("Mapping[str, object]", value)
