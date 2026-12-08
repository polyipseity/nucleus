"""Converge the per-user Windows services that run as scheduled tasks.

Every Windows scheduling primitive arrives as an injected :class:`Tasks`, so the
decisions here stay testable off Windows; the caller supplies the live one.
Disabling a service removes its task, because the DSC document has no
disable-and-remove toggle. Enabling either registers the task or, where the
original delegated registration to DSC, reports the binary it found.
"""

import json
import sys
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from nucleus.core import output

"""Public API of this module."""
__all__ = (
    "Tasks",
    "camilladsp_gui_service",
    "camilladsp_heartbeat_service",
    "camilladsp_service",
    "discord_music_rpc",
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

    def existing(self, name: str) -> "TaskState | None":
        """Return the live task's state, or ``None`` when it is not registered."""
        ...

    def unregister(self, name: str) -> None:
        """Remove a registered task."""
        ...

    def register(self, name: str, execute: str, argument: str) -> None:
        """Register a task under a name, with an execute path and its argument."""
        ...

    def restart(self, name: str) -> None:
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
    wrapper: Callable[[], Path],
) -> None:
    """Register or remove the camilladsp supervisor task.

    The wrapper never pushes a config: the heartbeat is the only writer of the
    audio graph, so pushing here too would race it at logon. Every parameter the
    wrapper declares is Mandatory, so the action has to bind all four or the
    task registers and then fails at logon.
    """
    name = _TASK_NAMES["camilladsp"]
    if not enabled:
        _remove(tasks, name, "camilladsp")
        return
    binary = home / ".local" / "bin" / "camilladsp.exe"
    if not binary.is_file():
        _say("camilladsp", f"binary not found at {binary}; run the setup first")
        return
    script = wrapper()
    state_file.parent.mkdir(parents=True, exist_ok=True)
    argument = (
        f'-File "{script}" -CamillaDSPBin "{binary}" -Port {port} '
        f'-LogFile "{log_file}" -StateFile "{state_file}"'
    )
    _register(tasks, name, "camilladsp", argument=argument)


def camilladsp_gui_service(*, enabled: bool, tasks: Tasks, home: Path) -> None:
    """Register or remove the CamillaGUI backend task.

    Registration belongs to the DSC document, so enabling only confirms the
    binary is present and says where the task comes from.
    """
    name = _TASK_NAMES["camilladsp-gui"]
    if not enabled:
        _remove(tasks, name, "camillagui-backend")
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
    *, enabled: bool, tasks: Tasks, wrapper: Callable[[], Path], port: int
) -> None:
    """Register or remove the heartbeat task after writing its stream wrapper.

    A scheduled task cannot redirect a child's streams, so the task runs a
    wrapper that writes ``stdout.log`` and ``stderr.log`` apart. ``wrapper``
    writes it and returns its path, which the task action names.
    """
    name = _TASK_NAMES["camilladsp-heartbeat"]
    if not enabled:
        _remove(tasks, name, "camilladsp-heartbeat")
        return
    script = wrapper()
    _register(
        tasks, name, "camilladsp-heartbeat", argument=f'-File "{script}" -Port {port}'
    )


def discord_music_rpc(
    *,
    enabled: bool,
    tasks: Tasks,
    deploy: Callable[[], None],
    on_path: Callable[[str], bool],
) -> None:
    """Register or remove the Discord Music RPC task and link its config.

    The app reads the upstream ``config.yaml`` while the repository file is
    ``config.yml``, so the deployed name is not the source name.
    """
    name = _TASK_NAMES["discord-music-rpc"]
    if not enabled:
        _remove(tasks, name, "discord-music-rpc")
        return
    deploy()
    if not on_path("discord-music-rpc"):
        _say(
            "discord-music-rpc",
            "binary not found in PATH; run an apply to converge the uv install",
        )
        return
    _say("discord-music-rpc", "task registration delegated to DSC")


def _remove(tasks: Tasks, name: str, command: str) -> None:
    """Unregister ``name`` when it exists, reporting under ``command``."""
    if tasks.existing(name) is None:
        return
    tasks.unregister(name)
    _say(command, f"removed scheduled task '{name}' (disabled)")


def _register(tasks: Tasks, name: str, command: str, *, argument: str) -> None:
    """Register ``name``, restarting it when it was already running.

    The restart closes the gap a re-registration opens: unregistering kills the
    live instance, and the fresh registration waits for the next logon trigger.
    """
    previous = tasks.existing(name)
    was_running = previous is not None and previous.running
    if previous is not None:
        tasks.unregister(name)
    tasks.register(name, "pwsh.exe", argument)
    _say(command, f"registered scheduled task '{name}'")
    if was_running:
        tasks.restart(name)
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

    A missing document or an undeclared port is the original's fallback rather
    than an error, because the task can run before the file is provisioned.
    """
    if not services_json.is_file():
        return _DEFAULT_PORT
    document = json.loads(services_json.read_text())
    if not isinstance(document, Mapping):
        return _DEFAULT_PORT
    camilladsp = document.get("camilladsp")
    if not isinstance(camilladsp, Mapping):
        return _DEFAULT_PORT
    network = camilladsp.get("network")
    if not isinstance(network, Mapping):
        return _DEFAULT_PORT
    websocket = network.get("websocket")
    if not isinstance(websocket, Mapping):
        return _DEFAULT_PORT
    port = websocket.get("port")
    return port if isinstance(port, int) else _DEFAULT_PORT
