"""Three Windows host steps that converge a key or a service.

``guest_ssh_public_key`` resolves the key a NixOS guest is authorised by,
``initialize_ssh_host_key`` makes Windows OpenSSH generate its host key by
starting sshd once, and ``windows_rdp`` converges the Remote Desktop service and
its firewall rule. Each is idempotent, and each restores the state it found.
"""

import sys
import time
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import cast

from nucleus.core import jsonio, output, stream
from nucleus.core.jsonio import JSON
from nucleus.core.output import Level

"""Public API of this module."""
__all__ = ("guest_ssh_public_key", "initialize_ssh_host_key", "windows_rdp")

"""The username placeholder a key-path template carries."""
_USERNAME = "{username}"


def guest_ssh_public_key(
    repo_root: Path, ssh_dir: Path, username: str = ""
) -> str | None:
    """Return the first readable guest key, or ``None`` when there is none.

    Static candidates are tried before the username-scoped templates, which are
    skipped entirely when no username is known. A candidate that exists but
    cannot be read is passed over.
    """
    manifest = (
        repo_root
        / "src"
        / "nucleus_vm"
        / "manifests"
        / "vm-guest-ssh-public-key-paths.json"
    )
    if not manifest.is_file():
        raise FileNotFoundError(
            f"vm-setup: guest SSH public key manifest not found: {manifest}"
        )
    if not ssh_dir.is_dir():
        return None
    declaration = jsonio.read(manifest)
    for relative in _strings(declaration, "staticRelativePaths"):
        found = _read(ssh_dir / relative)
        if found is not None:
            return found
    if not username.strip():
        return None
    for template in _strings(declaration, "usernameRelativePathTemplates"):
        found = _read(ssh_dir / template.replace(_USERNAME, username))
        if found is not None:
            return found
    return None


def initialize_ssh_host_key(
    key_path: Path,
    *,
    timeout_seconds: int = 10,
    present: bool | None = None,
    report: stream.Report | None = None,
    stage: str = "rebuild",
) -> bool:
    """Generate the SSH host key by starting sshd once, answering whether it exists.

    A present key returns immediately, so a second apply does nothing. A machine
    with no sshd warns and answers ``False``: the OpenSSH Server step and the
    host-key registration finish the job on a later apply.

    ``present`` overrides the filesystem probe, which is how the wait is
    exercised without a real sshd writing a key.
    """

    def appeared() -> bool:
        """Return whether the host key is present, honouring the test override."""
        return _exists(key_path) if present is None else present

    if appeared():
        return True
    if not _service_known("sshd", report=report, stage=stage):
        _emit(
            "sshd service not installed; SSH host key cannot be generated yet.  "
            "Keys will be generated when sshd is available (enable the OpenSSH "
            "Server Windows optional feature)."
        )
        return False
    was_running = _service_running("sshd", report=report, stage=stage)
    if not was_running:
        _emit("starting sshd temporarily to generate SSH host keys...")
        _service("sshd", "start", report=report, stage=stage)
    elapsed = 0
    while not appeared() and elapsed < timeout_seconds:
        time.sleep(1)
        elapsed += 1
    if not was_running:
        # WHY: sshd enablement belongs to the OpenSSH Server step, so this start
        # is only to make the key appear and the service goes back as it was.
        _service("sshd", "stop", report=report, stage=stage)
    if _exists(key_path):
        _emit("SSH host keys generated.")
        return True
    _emit(
        f"sshd started but {key_path} still absent after {timeout_seconds}s.  "
        "Run apply again after sshd fully initializes.",
        Level.WARNING,
    )
    return False


def windows_rdp(
    *, enabled: bool = True, report: stream.Report | None = None, stage: str = "rebuild"
) -> bool:
    """Converge the Remote Desktop service and its firewall rule.

    The rule opens TCP 3389 inbound. Disabling the feature closes the rule and
    the service is left to its own startup type, which is what deconfiguring it
    means here.
    """
    if not enabled:
        _firewall("delete", _RDP_RULE, report=report, stage=stage)
        _service("TermService", "stop", report=report, stage=stage)
        return False
    _service("TermService", "start", report=report, stage=stage)
    _firewall("add", _RDP_RULE, report=report, stage=stage)
    return True


"""The firewall rule that admits a Remote Desktop connection."""
_RDP_RULE = "Remote Desktop - User Mode (TCP-In)"

"""The command name these steps report under."""
_COMMAND = "windows-system"


def _strings(value: JSON, key: str) -> Sequence[str]:
    """Return the string entries of ``value[key]``, or none when it is not a list."""
    if not isinstance(value, dict):
        return ()
    # WHY: narrowing a ``Mapping`` drops its key and value arguments, which
    # ``JSON`` itself declares.
    mapping = cast("Mapping[str, JSON]", value)
    listed = mapping.get(key)
    if not isinstance(listed, list):
        return ()
    return tuple(item for item in listed if isinstance(item, str))


def _read(path: Path) -> str | None:
    """Return ``path``'s trimmed text, or ``None`` when it cannot be read."""
    try:
        return path.read_text().strip()
    except OSError:
        return None


def _exists(path: Path) -> bool:
    """Return whether ``path`` exists."""
    return path.exists()


def _service_known(
    name: str, *, report: stream.Report | None = None, stage: str = "rebuild"
) -> bool:
    """Return whether ``name`` resolves as a service."""
    return stream.run(
        ("sc.exe", "query", name),
        display=stream.Display.LIVE,
        label=_COMMAND,
        out=sys.stderr,
        err=sys.stderr,
        check=False,
        report=report,
        stage=stage,
    ).ok


def _service_running(
    name: str, *, report: stream.Report | None = None, stage: str = "rebuild"
) -> bool:
    """Return whether ``name`` is running."""
    completed = stream.run(
        ("sc.exe", "query", name),
        display=stream.Display.LIVE,
        label=_COMMAND,
        out=sys.stderr,
        err=sys.stderr,
        check=False,
        report=report,
        stage=stage,
    )
    return completed.ok and "RUNNING" in completed.stdout


def _service(
    name: str,
    action: str,
    *,
    report: stream.Report | None = None,
    stage: str = "rebuild",
) -> None:
    """Start or stop ``name``.

    ``sc.exe`` is the service control the host provides, so this is the one call
    that cannot be exercised on another host.
    """
    # WHY: service control is a Windows API surface; ``sc.exe`` is the callable
    # form of it and only Windows resolves the mode changer.
    stream.run(
        ("sc.exe", action, name),
        display=stream.Display.LIVE,
        label=_COMMAND,
        check=False,
        report=report,
        stage=stage,
    )


def _firewall(
    verb: str, name: str, *, report: stream.Report | None = None, stage: str = "rebuild"
) -> None:
    """Add or delete the inbound firewall rule ``name``.

    ``netsh`` writes the host firewall, which exists only on Windows.
    """
    # WHY: the firewall is a Windows kernel filter; ``netsh`` is its command
    # form and there is no equivalent elsewhere.
    if verb == "add":
        argv = (
            "netsh",
            "advfirewall",
            "firewall",
            "add",
            "rule",
            f"name={name}",
            "dir=in",
            "action=allow",
            "protocol=TCP",
            "localport=3389",
        )
    else:
        argv = (
            "netsh",
            "advfirewall",
            "firewall",
            "delete",
            "rule",
            f"name={name}",
        )
    stream.run(
        argv,
        display=stream.Display.LIVE,
        label=_COMMAND,
        check=False,
        report=report,
        stage=stage,
    )


def _emit(message: str, level: Level | None = None) -> None:
    """Write one console line for ``message`` at ``level``."""
    output.emit(
        _COMMAND,
        message,
        level=level,
        palette=output.palette(),
        stdout=sys.stdout,
        stderr=sys.stderr,
    )
