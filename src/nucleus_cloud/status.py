"""``cloud status`` and ``cloud restart`` over the platform mount table.

``status`` reports each enabled mount from the mount table and then the last 20
lines of that mount's retained log. ``restart`` stops the rclone process whose
command line carries the mount point and lets the platform manager remount it:
launchd's KeepAlive or systemd's ``Restart=always`` starts the replacement
within its 30 second throttle. The mount point is the match key because it is
the one argument unique to this instance, and the wrapper keeps no pid file by
design.
"""

import json
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path

from nucleus.core import jsonio, process, stream
from nucleus_cloud import console, context, mounts, registry, usage

"""The label every cloud process line carries."""
_LABEL = "cloud"

"""Public API of this module."""
__all__ = ("restart", "run")

"""The CIM scan ``_scan`` runs on Windows: one ``pid command line`` row per rclone."""
_WINDOWS_SCAN = (
    "Get-CimInstance -ClassName Win32_Process -Filter \"Name = 'rclone.exe'\" | "
    'ForEach-Object { "$($_.ProcessId) $($_.CommandLine)" }'
)


def run(arguments: Sequence[str]) -> int:
    """Run ``cloud status`` and return its exit code."""
    as_json = False
    for token in arguments:
        match token:
            case "-h" | "--help":
                usage.write()
                return 0
            case "--json":
                as_json = True
            case _:
                console.error(f"unsupported argument '{token}'", show_usage=True)
    entry, root = _cloud_entry()
    targets = _targets(entry, root)
    if not targets:
        if as_json:
            sys.stdout.write("[]\n")
        else:
            console.say(
                f"no enabled cloud mounts are declared for user '{context.username()}'"
            )
        return 0
    if as_json:
        _write_json(targets)
        return 0
    for target in targets:
        detail = mounts.state(target.mount_point)
        if detail == "present":
            console.say(f"{target.mount_id} up {target.mount_point}")
        elif detail.startswith("unknown:"):
            console.warn(
                f"{target.mount_id} state unknown "
                f"({detail.removeprefix('unknown:')}) at {target.mount_point}"
            )
        else:
            console.say(f"{target.mount_id} down {target.mount_point}")
        console.say(f"--- {target.mount_id} log (last 20 lines) ---")
        if target.log_file.is_file():
            sys.stdout.write(mounts.tail_text(target.log_file))
        else:
            console.say(f"(no log yet at {target.log_file})")
    return 0


def restart(args: Sequence[str]) -> int:
    """Run ``cloud restart`` and return its exit code.

    ``restart`` reads no arguments, so a stray token is not a caller mistake.
    """
    del args
    entry, root = _cloud_entry()
    targets = _targets(entry, root)
    if not targets:
        console.say(
            f"no enabled cloud mounts are declared for user '{context.username()}'"
        )
        return 0
    for target in targets:
        completed = _scan()
        if not completed.ok:
            console.warn(
                f"{target.mount_id} could not scan processes for the mount point; "
                "restart skipped"
            )
            continue
        pids = _matching_pids(completed.stdout, target.mount_point)
        if pids:
            for pid in pids:
                _stop(pid)
            console.say(
                f"{target.mount_id} rclone stopped; "
                "the platform manager remounts it within 30s"
            )
        else:
            console.say(
                f"{target.mount_id} has no running rclone; "
                "the platform manager starts it on its next beat"
            )
    return 0


def _cloud_entry() -> tuple[Mapping[str, jsonio.JSON], Path]:
    """Return the cloud-drive host entry and the checkout it came from."""
    root = context.repository_root()
    path = root / "src" / "nucleus_svc" / "services.json"
    if not path.is_file():
        console.error(f"services registry not found at {path}")
    document = context.services_document()
    service = context.object_of(document.get("cloud-drive"))
    hosts = None if service is None else context.object_of(service.get("hosts"))
    entry = None if hosts is None else context.object_of(hosts.get(context.host_name()))
    if entry is None:
        console.error(
            f"no cloud-drive service entry for host '{context.host_name()}' in {path}"
        )
    return entry, root


def _targets(entry: Mapping[str, jsonio.JSON], root: Path) -> tuple[mounts.Target, ...]:
    """Return one target per enabled mount of the invoking user."""
    name = context.username()
    document = registry.load(root)
    return mounts.targets(entry, registry.mounts(document, name), context.home())


def _write_json(targets: Sequence[mounts.Target]) -> None:
    """Write the single-line JSON array ``status --json`` promises."""
    items: list[str] = []
    for target in targets:
        detail = mounts.state(target.mount_point)
        if detail == "present":
            up = True
            state = "up"
        elif detail.startswith("unknown:"):
            up = False
            state = detail
        else:
            up = False
            state = "down"
        tail: tuple[str, ...] = ()
        if target.log_file.is_file():
            tail = mounts.tail_lines(target.log_file)
        entry: dict[str, jsonio.JSON] = {
            "id": target.mount_id,
            "mount_point": target.mount_point,
            "log_file": str(target.log_file),
            "state": state,
            "up": up,
            "log_tail": list(tail),
        }
        # WHY compact separators and no ASCII escaping: status --json writes
        # one compact, UTF-8 object per mount, a stable machine surface.
        items.append(json.dumps(entry, ensure_ascii=False, separators=(",", ":")))
    sys.stdout.write(f"[{','.join(items)}]\n")


def _matching_pids(table: str, mount_point: str) -> tuple[str, ...]:
    """Return the pids whose command line carries ``mount_point``."""
    pids: list[str] = []
    for line in table.splitlines():
        if "rclone mount " not in line or f" {mount_point}" not in line:
            continue
        fields = line.split()
        if fields:
            pids.append(fields[0])
    return tuple(pids)


def _scan() -> process.Completed:
    """Return the process table in the shape ``_matching_pids`` reads.

    Windows has no ``ps``: the platform's own surface is CIM, whose
    ``Win32_Process`` rows carry the same ``pid`` and command line. The table is
    printed as ``pid command line`` lines so both hosts feed one matcher.
    """
    if sys.platform == "win32":
        return stream.run(
            (
                process.executable("pwsh"),
                "-NoProfile",
                "-Command",
                _WINDOWS_SCAN,
            ),
            display=stream.Display.LIVE,
            label=_LABEL,
            check=False,
            out=sys.stderr,
            err=sys.stderr,
        )
    return stream.run(
        ("ps", "-eo", "pid=,args="),
        display=stream.Display.LIVE,
        label=_LABEL,
        check=False,
        out=sys.stderr,
        err=sys.stderr,
    )


def _stop(pid: str) -> None:
    """Stop one rclone process through the platform's own signal.

    WHY unchecked: a process that exits between the scan and the signal is
    expected, and status re-reads the real state.
    """
    if sys.platform == "win32":
        stream.run(
            (
                process.executable("pwsh"),
                "-NoProfile",
                "-Command",
                f"Stop-Process -Id {pid}",
            ),
            display=stream.Display.LIVE,
            label=_LABEL,
            check=False,
        )
        return
    stream.run(
        ("kill", "-TERM", pid),
        display=stream.Display.LIVE,
        label=_LABEL,
        check=False,
    )
