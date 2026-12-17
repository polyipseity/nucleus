"""Four small Windows system steps that converge a file or a directory.

``agent_host_shell`` writes the wrapper a VS Code profile points at,
``terminal_activations`` runs whatever a manifest lists, ``ensure_log_dir``
creates the log subdirectories every service declares, and
``replica_sync_scheduled_task`` checks the replica sync's handover exists and
removes the task when the feature is off.

Each keeps its original's tolerance: a missing manifest is a no-op rather than a
failure, a failing activation is a warning the apply continues past, and a task
that the DSC file owns is removed here only when it is being disabled.
"""

import shutil
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import cast

from nucleus.core import jsonio, output, process
from nucleus.core.jsonio import JSON
from nucleus.core.output import Level
from nucleus_windows import log_management

"""Public API of this module."""
__all__ = (
    "agent_host_shell",
    "ensure_log_dir",
    "replica_sync_scheduled_task",
    "terminal_activations",
)

"""The command name these steps report under."""
_COMMAND = "nucleus-system"

"""The wrapper name a VS Code profile points at. Path-only consumer, not an app."""
_WRAPPER = "nucleus-agent-host-shell.ps1"

"""The scheduled task the DSC file registers for the daily replica sync."""
_REPLICA_TASK = "NucleusReplicaSyncDaily"


def agent_host_shell(program_data: Path) -> Path:
    """Write the agent-host wrapper below ``program_data`` and return its path.

    The wrapper exports the two detection variables and then starts a shell, so
    an editor profile that names this path gets an agent-marked session.
    """
    wrapper = program_data / "nucleus" / "bin" / _WRAPPER
    wrapper.parent.mkdir(parents=True, exist_ok=True)
    # WHY: a ``.ps1`` a ``.cmd`` launcher runs, so the bytes are a command
    # script rather than a Python value; the double percent-free text is static.
    wrapper.write_text(
        "@echo off\nSET NUCLEUS_AGENT_SESSION=1\nSET VSCODE_AGENT=1\npowershell.exe\n"
    )
    _emit(_COMMAND, f"wrote {wrapper}")
    return wrapper


def terminal_activations(local_app_data: Path) -> tuple[str, ...]:
    """Run every command a terminal-activation manifest lists, then remove it.

    The manifest is written by a host that needs a real terminal, so on Windows
    it is normally absent and this answers nothing. A failing command is a
    warning rather than an error, because the apply continues past it.
    """
    manifest = local_app_data / "nucleus" / "terminal-activations.list"
    if not manifest.exists():
        return ()
    lines = tuple(
        line.strip()
        for line in manifest.read_text().splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    )
    manifest.unlink()
    if not lines:
        return ()
    _emit(_COMMAND, f"running {len(lines)} terminal-context activation(s)...")
    for line in lines:
        _emit(_COMMAND, line)
        completed = process.run((*_shell(), "-Command", line), check=False)
        if not completed.ok:
            _emit(
                _COMMAND,
                f"command exited with error (continuing): {completed.stderr}",
                Level.WARNING,
            )
    return lines


def ensure_log_dir(services_json: Path, repo_root: Path) -> tuple[Path, ...]:
    """Create every log subdirectory ``services_json`` declares, in order.

    Both roots come from :mod:`nucleus_windows.log_management`, so this step and
    a service that writes its own log agree on where the directories are.
    """
    declaration = _services(jsonio.read(services_json))
    created: list[Path] = []
    for name in sorted(declaration):
        dirs = _dirs(declaration[name])
        for root, key in (
            (log_management.system_log_dir(repo_root), "system"),
            (log_management.log_dir(repo_root), "user"),
        ):
            for subdir in _names(dirs.get(key)):
                path = root / subdir
                path.mkdir(parents=True, exist_ok=True)
                created.append(path)
    return tuple(created)


def replica_sync_scheduled_task(repo_root: Path, *, enabled: bool) -> bool:
    """Converge the replica sync task, answering whether it should exist.

    Registration belongs to ``scheduler-user.dsc.yml``, so an enabled sync only
    checks that the handover it calls exists, and a disabled one removes a task
    that is present. A missing handover is a warning, not a failure: the DSC file
    registers the task either way and the apply continues.
    """
    if not enabled:
        if _task_exists(_REPLICA_TASK):
            _unregister(_REPLICA_TASK)
            _emit(_COMMAND, f"removed scheduled task '{_REPLICA_TASK}' (disabled)")
        return False
    handover = repo_root / "src" / "scripts" / "lib" / "python-handover.ps1"
    if not handover.is_file():
        _emit(
            _COMMAND, f"cloud sync handover not found at '{handover}'.", Level.WARNING
        )
        return False
    _emit(_COMMAND, "task registration delegated to DSC (scheduler-user.dsc.yml)")
    return True


def _emit(command: str, message: str, level: Level | None = None) -> None:
    """Write one console line for ``command`` at ``level``."""
    output.emit(
        command,
        message,
        level=level,
        palette=output.palette(),
        stdout=sys.stdout,
        stderr=sys.stderr,
    )


def _shell() -> tuple[str, ...]:
    """Return the shell a manifest line runs in."""
    return ("pwsh",)


def _services(value: JSON) -> Mapping[str, JSON]:
    """Return the service declarations in ``services_json``, keyed by name."""
    return _object(value)


def _dirs(value: JSON) -> Mapping[str, JSON]:
    """Return one service's declared log directories, keyed by root."""
    logging = _object(value).get("logging")
    return _object(_object(logging).get("dirs"))


def _names(value: JSON) -> tuple[str, ...]:
    """Return the subdirectory names a declared list holds."""
    if not isinstance(value, list):
        return ()
    return tuple(item for item in value if isinstance(item, str))


def _object(value: JSON) -> Mapping[str, JSON]:
    """Return ``value`` as an object, or an empty one when it is not."""
    if not isinstance(value, Mapping):
        return dict[str, JSON]()
    # WHY: narrowing a ``Mapping`` drops its key and value arguments, which
    # ``JSON`` itself declares.
    return cast("Mapping[str, JSON]", value)


def _task_exists(name: str) -> bool:
    """Return whether Task Scheduler knows ``name``.

    Only Windows has Task Scheduler, so anywhere else the answer is that no such
    task exists rather than a failure.
    """
    if shutil.which(_shell()[0]) is None:
        return False
    completed = process.run(
        (*_shell(), "-NoProfile", "-Command", f"Get-ScheduledTask -TaskName '{name}'"),
        check=False,
    )
    return completed.ok


def _unregister(name: str) -> None:
    """Remove the scheduled task ``name``."""
    # WHY: task removal is a Task Scheduler call, and only Windows has one.
    process.run(
        (
            *_shell(),
            "-NoProfile",
            "-Command",
            f"Unregister-ScheduledTask -TaskName '{name}' -Confirm:$false",
        ),
        check=False,
    )
