"""Fixtures that keep every svc test away from a real supervisor or service.

No test may start, stop, or restart anything: the process runner is replaced by
a recorder, so a call the code should not make fails the assertion instead of
touching this machine.
"""

import json
from collections.abc import Sequence
from pathlib import Path

import pytest

from nucleus.core import jsonio, process, stream
from nucleus_svc import context, liveness, registry, timing

"""Public API of this test configuration module (empty)."""
__all__ = ()


class Runner:
    """A ``stream.run`` replacement that records argv and replays canned replies."""

    def __init__(self) -> None:
        """Start with no calls, no rules, and a failing default."""
        self.calls: list[tuple[str, ...]] = []
        self.options: list[dict[str, object]] = []
        self.rules: list[tuple[tuple[str, ...], tuple[int, str, str]]] = []

    def rule(
        self, prefix: Sequence[str], *, code: int = 0, out: str = "", err: str = ""
    ) -> None:
        """Answer every argv starting with ``prefix``."""
        self.rules.insert(0, (tuple(prefix), (code, out, err)))

    def __call__(self, argv: Sequence[str], **options: object) -> process.Completed:
        """Record ``argv`` and its options and return the canned reply."""
        key = tuple(argv)
        self.calls.append(key)
        self.options.append(dict(options))
        for prefix, answer in self.rules:
            if key[: len(prefix)] == prefix:
                code, out, err = answer
                return process.Completed(
                    argv=key, returncode=code, stdout=out, stderr=err
                )
        return process.Completed(argv=key, returncode=1, stdout="", stderr="")

    def ran(self, *prefix: str) -> bool:
        """Return whether any recorded call starts with ``prefix``."""
        return any(call[: len(prefix)] == prefix for call in self.calls)


"""The registry every test starts from: one user agent, one system daemon, one cloud prefix."""
_SERVICES: dict[str, jsonio.JSON] = {
    "$logging": {
        "MacBook": {"logDir": "~/logs", "systemLogDir": "/system/logs"},
        "NixOS": {
            "logDir": "~/.local/share/nucleus/logs",
            "systemLogDir": "/var/lib/nucleus/logs",
        },
    },
    "demo-agent": {
        "displayName": "Demo Agent",
        "network": {"default": {"host": "127.0.0.1", "port": 9000, "protocol": "tcp"}},
        "logging": {"dirs": {"user": ["demo-agent"], "system": []}},
        "hosts": {
            "MacBook": {
                "type": "macos-launchctl",
                "service": "local.demo-agent",
                "scope": "user",
                "launchdDomain": "gui",
            },
            "NixOS": {
                "type": "nixos-systemctl",
                "service": "demo-agent.service",
                "scope": "user",
            },
        },
    },
    "demo-daemon": {
        "displayName": "Demo Daemon",
        "hosts": {
            "MacBook": {
                "type": "macos-launchctl",
                "service": "local.demo-daemon",
                "scope": "system",
                "launchdDomain": "system",
            },
            "NixOS": {
                "type": "nixos-systemctl",
                "service": "demo-daemon.service",
                "scope": "system",
            },
        },
    },
    "cloud-drive": {
        "displayName": "Cloud Drive",
        "hosts": {
            "MacBook": {
                "type": "macos-launchctl",
                "service": "local.cloud-mount.",
                "scope": "user",
                "launchdDomain": "gui",
                "prefixMatch": True,
                "logging": {"instanceDirs": {"user": ["cloud-drive-mount-<instance>"]}},
            },
            "NixOS": {
                "type": "nixos-systemctl",
                "service": "cloud-mount@",
                "scope": "system",
                "prefixMatch": True,
            },
        },
    },
}

"""The mounts the user registry configures for the cloud prefix."""
_MOUNTS: list[jsonio.JSON] = [
    {
        "id": "iCloud",
        "localPath": "clouds/iCloud",
        "enable": True,
        "remoteName": "iCloud",
    },
    {"id": "Off", "localPath": "clouds/Off", "enable": False, "remoteName": "Off"},
]


@pytest.fixture(autouse=True)
def _clean_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    """Clear every variable the command reads so one test cannot seed another."""
    for name in (
        "NUCLEUS_HOST",
        "NUCLEUS_LOG_DIR",
        "NUCLEUS_SYSTEM_LOG_DIR",
        "NUCLEUS_USERNAME",
        "NUCLEUS_USER_ROOT",
        "NUCLEUS_TEST_POLL_INTERVAL",
        "SUDO_UID",
        "SVC_DOMAIN_FILTER",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("NUCLEUS_TEST_POLL_INTERVAL", "0.001")
    monkeypatch.setattr(timing, "sleep", lambda _seconds: None)


@pytest.fixture(autouse=True)
def _published_environment_is_local(restore_published_environment: None) -> None:
    """Restore the XDG directories ``daemons.caddy`` publishes for the child it execs.

    ``caddy run`` reads ``XDG_CONFIG_HOME`` and ``XDG_DATA_HOME`` from its own
    process, so the daemon sets them under the service root, which is harmless for
    the short-lived process it serves. Keeping them would hand them to every later
    test on the same xdist worker, so the tests/conftest.py guard fails any suite
    that leaks one without this declaration.
    """


@pytest.fixture(autouse=True)
def _no_network(monkeypatch: pytest.MonkeyPatch) -> None:
    """Report the liveness column as unknown instead of opening a socket."""
    monkeypatch.setattr(liveness, "probe", lambda _endpoint: None)


@pytest.fixture
def runner(monkeypatch: pytest.MonkeyPatch) -> Runner:
    """Replace every child process with a recorder."""
    fake = Runner()
    fake.rule(("sudo", "-v"), code=0)
    fake.rule(("sudo", "-n", "-v"), code=0)
    monkeypatch.setattr(stream, "run", fake)
    return fake


@pytest.fixture
def home(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """Point ``HOME``, ``USERPROFILE``, and the USER root at the temporary directory.

    WHY both home variables: POSIX expands ``~`` from ``HOME``, while ``ntpath``
    reads ``USERPROFILE`` first, so a suite that set only ``HOME`` redirected
    nothing on the Windows runner and every log root read the real profile.
    """
    root = tmp_path / "home"
    root.mkdir()
    monkeypatch.setenv("HOME", str(root))
    monkeypatch.setenv("USERPROFILE", str(root))
    monkeypatch.setenv("NUCLEUS_USER_ROOT", str(root / "nucleus"))
    return root


@pytest.fixture
def repo(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """Point the registry at a temporary checkout."""
    root = tmp_path / "repo"
    modules = root / "src" / "nucleus_svc"
    modules.mkdir(parents=True)
    (modules / "services.json").write_text(json.dumps(_SERVICES), encoding="utf-8")
    monkeypatch.setattr(context, "repository_root", lambda: root)
    monkeypatch.setattr(registry, "configured_mounts", lambda _host: tuple(_MOUNTS))
    return root


@pytest.fixture
def mounts() -> tuple[jsonio.JSON, ...]:
    """Return the mounts the registry fixture configures for the cloud prefix."""
    return tuple(_MOUNTS)


@pytest.fixture
def macos(monkeypatch: pytest.MonkeyPatch) -> None:
    """Select the macOS host, the invoking user, a fixed macOS version, and sudo."""
    monkeypatch.setattr(context, "host_name", lambda: "MacBook")
    monkeypatch.setattr(context, "elevated", lambda: False)
    monkeypatch.setattr(context, "uid", lambda: 501)
    monkeypatch.setattr(context, "real_uid", lambda: 501)
    monkeypatch.setattr("nucleus_svc.cli.shutil.which", lambda name: f"/usr/bin/{name}")
    # WHY a pinned release: the unload picks ``bootout --wait`` from the host's
    # macOS version, so an assertion would otherwise hold on one machine and
    # not the next. Both branches of that decision are pinned in test_probes.
    monkeypatch.setattr(
        "nucleus_svc.supervisor.platform.mac_ver",
        lambda: ("15.6", ("", "", ""), "arm64"),
    )


@pytest.fixture
def nixos(monkeypatch: pytest.MonkeyPatch) -> None:
    """Select the NixOS host, the invoking user, and a sudo binary."""
    monkeypatch.setattr(context, "host_name", lambda: "NixOS")
    monkeypatch.setattr(context, "elevated", lambda: False)
    monkeypatch.setattr(context, "uid", lambda: 501)
    monkeypatch.setattr(context, "real_uid", lambda: 501)
    monkeypatch.setattr("nucleus_svc.cli.shutil.which", lambda name: f"/usr/bin/{name}")
