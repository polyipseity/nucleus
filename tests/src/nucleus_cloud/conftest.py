"""Fixtures that keep every cloud test away from a real mount or a real drive.

No test may start rclone, read the real mount table, or touch a user's cloud
directory: ``nucleus.core.stream.run`` is replaced by a recorder, so a command
the code should not run fails the assertion instead of reaching this machine.
A test's registry is written as the domain files ``nucleus.core.users`` reads,
so the assembly itself is exercised rather than replaced.
"""

import json
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import cast

import pytest

from nucleus.core import process, stream
from nucleus_cloud import context

"""Public API of this test configuration module (empty)."""
__all__ = ()

"""The real runner, before any test fixture replaces it."""
_REAL_RUN = stream.run


class Runner:
    """A ``stream.run`` replacement that records argv and replays canned replies."""

    def __init__(self) -> None:
        """Start with no calls, no rules, no queued replies, and a failing default."""
        self.calls: list[tuple[str, ...]] = []
        self.options: list[Mapping[str, object]] = []
        self.rules: list[tuple[tuple[str, ...], tuple[int, str, str]]] = []
        self.queues: list[tuple[tuple[str, ...], list[tuple[int, str, str]]]] = []

    def rule(
        self, prefix: Sequence[str], *, code: int = 0, out: str = "", err: str = ""
    ) -> None:
        """Answer every argv starting with ``prefix``."""
        self.rules.insert(0, (tuple(prefix), (code, out, err)))

    def queue(
        self, prefix: Sequence[str], replies: Sequence[tuple[int, str, str]]
    ) -> None:
        """Answer successive calls starting with ``prefix`` in order, then repeat the last."""
        self.queues.append((tuple(prefix), list(replies)))

    def __call__(self, argv: Sequence[str], **options: object) -> process.Completed:
        """Record ``argv`` and return its canned reply."""
        key = tuple(argv)
        self.calls.append(key)
        self.options.append(options)
        for prefix, replies in self.queues:
            if key[: len(prefix)] == prefix and replies:
                code, out, err = replies[0] if len(replies) == 1 else replies.pop(0)
                return process.Completed(
                    argv=key, returncode=code, stdout=out, stderr=err
                )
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

    def argv(self, *prefix: str) -> list[tuple[str, ...]]:
        """Return every recorded call that starts with ``prefix``."""
        return [call for call in self.calls if call[: len(prefix)] == prefix]

    def environment(self, *prefix: str) -> Mapping[str, str] | None:
        """Return the ``env`` option of the first recorded call with ``prefix``."""
        for call, options in zip(self.calls, self.options, strict=True):
            if call[: len(prefix)] != prefix:
                continue
            value = options.get("env")
            if not isinstance(value, Mapping):
                return None
            return {str(key): str(item) for key, item in value.items()}
        return None


"""The service registry every test starts from: one cloud-drive prefix entry."""
_SERVICES: dict[str, object] = {
    "$logging": {
        "MacBook": {"logDir": "~/logs", "systemLogDir": "/system/logs"},
        "NixOS": {
            "logDir": "~/.local/share/nucleus/logs",
            "systemLogDir": "/var/lib/nucleus/logs",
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

"""The user registry every test starts from: mounts, replicas, and replica gc."""
_REGISTRY: dict[str, object] = {
    "primaryUser": "tester",
    "tester": {
        "cloudDrives": {
            "mounts": [
                {
                    "id": "iCloud",
                    "localPath": "clouds/iCloud",
                    "remoteName": "iCloud",
                    "provider": "iCloud",
                    "name": "iCloud Drive",
                },
                {
                    "id": "Off",
                    "localPath": "clouds/Off",
                    "enable": False,
                    "remoteName": "Off",
                },
                {"id": "NoPath", "localPath": "", "remoteName": "NoPath"},
                {"id": "NoRemote", "localPath": "clouds/NoRemote"},
            ],
            "replicas": [
                {
                    "id": "GoogleDrive",
                    "enable": True,
                    "direction": "pull",
                    "localPath": "clouds/GoogleDrive",
                    "remotePath": "/",
                    "provider": "GoogleDrive",
                    "remoteName": "GoogleDrive",
                    "name": "Google Drive",
                    "readWrite": False,
                },
                {
                    "id": "iCloud",
                    "enable": True,
                    "direction": "pull",
                    "localPath": "clouds/iCloud",
                    "provider": "iCloud",
                    "remoteName": "iCloud",
                    "name": "iCloud Drive",
                },
                {
                    "id": "Push",
                    "enable": True,
                    "direction": "push",
                    "localPath": "clouds/Push",
                    "provider": "OneDrive",
                    "remoteName": "OneDrive",
                    "name": "Push",
                },
            ],
            "replicaGc": {
                "GoogleDrive": {
                    "files": [".DS_Store"],
                    "dirs": ["@eadir"],
                    "remoteExcludes": ["*.tmp"],
                    "blockedRoots": [],
                },
                "OneDrive": {
                    "files": [".DS_Store"],
                    "dirs": ["@eadir"],
                    "remoteExcludes": ["*.tmp"],
                    "blockedRoots": [],
                },
            },
        }
    },
}


@pytest.fixture(autouse=True)
def _clean_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    """Clear every variable the command reads so one test cannot seed another."""
    for name in (
        "NUCLEUS_HOST",
        "NUCLEUS_LOG_DIR",
        "NUCLEUS_REPO_ROOT",
        "NUCLEUS_REPO_ROOT_SYSTEM_FILE",
        "NUCLEUS_SYSTEM_LOG_DIR",
        "NUCLEUS_USER_ROOT",
        "RCLONE_CONFIG_PASS",
    ):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture(autouse=True)
def runner(monkeypatch: pytest.MonkeyPatch) -> Runner:
    """Replace every child process with a recorder.

    The filesystem helpers the mount and replica paths share are granted, so a
    test only declares what its own subject may call; every other program still
    fails by default, which makes an unexpected call visible. The Windows lock
    pair is granted too, because it is the same shared plumbing on that host.
    """
    fake = Runner()
    for permitted in (
        ("attrib.exe",),
        ("chmod",),
        ("find",),
        ("icacls.exe",),
        ("kill",),
        ("ln",),
        ("rm",),
    ):
        fake.rule(permitted)
    monkeypatch.setattr(stream, "run", fake)
    return fake


@pytest.fixture
def home(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """Point ``HOME``, ``USERPROFILE``, and the USER root at a temporary directory.

    WHY both variables: POSIX expands ``~`` from ``HOME``, while ``ntpath`` reads
    ``USERPROFILE`` first, so a suite that set only ``HOME`` redirected nothing
    on the Windows runner and every verb read the real profile.
    """
    root = tmp_path / "home"
    root.mkdir()
    monkeypatch.setenv("HOME", str(root))
    monkeypatch.setenv("USERPROFILE", str(root))
    monkeypatch.setenv("NUCLEUS_USER_ROOT", str(root / "nucleus"))
    return root


@pytest.fixture
def posix_platform(monkeypatch: pytest.MonkeyPatch) -> None:
    """Select the POSIX limb of the platform plumbing on any test machine.

    WHY: the replica lock is a mode-bit change on POSIX and an ACL change on
    Windows, and the mount table is a ``mount`` read on POSIX and a directory
    probe on Windows, so a test that asserts the POSIX argv names the limb it
    asserts. Only ``sys.platform`` moves: the ``host`` fixture still names the
    registry entry, and the Windows limb has its own tests.
    """
    monkeypatch.setattr(sys, "platform", "linux")


@pytest.fixture
def document() -> dict[str, object]:
    """Return the user registry document the tests start from."""
    return cast("dict[str, object]", json.loads(json.dumps(_REGISTRY)))


@pytest.fixture
def repo(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    runner: Runner,
    home: Path,
    document: dict[str, object],
) -> Path:
    """Point the checkout at a temporary tree that carries a registry and users."""
    root = tmp_path / "repo"
    modules = root / "src" / "nucleus_svc"
    modules.mkdir(parents=True)
    (modules / "services.json").write_text(json.dumps(_SERVICES), encoding="utf-8")
    (root / "src" / "users").mkdir()
    set_registry(root, document)
    monkeypatch.setattr(context, "repository_root", lambda: root)
    return root


@pytest.fixture
def host(monkeypatch: pytest.MonkeyPatch) -> None:
    """Select the macOS host and the invoking user without a child process."""
    monkeypatch.setattr(context, "host_name", lambda: "MacBook")
    monkeypatch.setattr(context, "username", lambda: "tester")


@pytest.fixture
def binaries(monkeypatch: pytest.MonkeyPatch) -> None:
    """Put rclone, nix, and systemctl on PATH without installing them."""
    available = {"rclone", "nix", "systemctl"}

    def which(name: str) -> str | None:
        """Resolve a permitted program name as PATH would."""
        return f"/usr/bin/{name}" if name in available else None

    monkeypatch.setattr("nucleus_cloud.setup.shutil.which", which)


def set_registry(root: Path, document: Mapping[str, object]) -> None:
    """Write ``document`` into ``root`` as the domain files the assembly reads.

    ``document`` is a registry-shaped mapping: one entry per username plus
    ``primaryUser``. Each user entry's ``cloudDrives`` becomes its
    ``cloud-drives.json`` and ``primaryUser`` becomes the profile's
    ``isPrimary``, which is all the cloud command projects from.
    """
    users_root = root / "src" / "users"
    for name, entries in document.items():
        if name == "primaryUser":
            continue
        body = cast("Mapping[str, object]", entries)
        directory = users_root / name
        directory.mkdir(parents=True, exist_ok=True)
        drives = body.get("cloudDrives", {})
        (directory / "cloud-drives.json").write_text(
            json.dumps(drives), encoding="utf-8"
        )
        (directory / "profile.json").write_text(
            json.dumps({"isPrimary": document.get("primaryUser") == name}),
            encoding="utf-8",
        )
