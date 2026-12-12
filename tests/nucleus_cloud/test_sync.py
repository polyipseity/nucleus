"""``cloud sync``: the pull-only replica sync and the trees it unlocks."""

import sys
from pathlib import Path

import pytest

from nucleus import Invocation
from nucleus_cloud import cli, usage

from .conftest import Runner, set_registry

"""Public API of this test module (empty)."""
__all__ = ()


def _run(*arguments: str) -> int:
    """Run the command with ``arguments`` and return its status."""
    return cli.main(Invocation("cloud", arguments, frozenset(), {}))


def _replicas(*entries: dict[str, object]) -> dict[str, object]:
    """Return a registry document whose only replicas are ``entries``."""
    return {
        "primaryUser": "tester",
        "tester": {
            "cloudDrives": {
                "mounts": [],
                "replicas": list(entries),
                "replicaGc": {
                    "GoogleDrive": {
                        "files": [".DS_Store"],
                        "dirs": [],
                        "remoteExcludes": ["*.tmp"],
                        "blockedRoots": [],
                    },
                    "OneDrive": {
                        "files": [".DS_Store"],
                        "dirs": [],
                        "remoteExcludes": ["*.tmp"],
                        "blockedRoots": [],
                    },
                },
            }
        },
    }


def _drive(**overrides: object) -> dict[str, object]:
    """Return one enabled pull replica, overridden by ``overrides``."""
    entry: dict[str, object] = {
        "id": "GoogleDrive",
        "enable": True,
        "direction": "pull",
        "localPath": "clouds/GoogleDrive",
        "remotePath": "/",
        "provider": "GoogleDrive",
        "readWrite": False,
        "name": "Google Drive",
    }
    entry.update(overrides)
    return entry


def test_sync_help_prints_the_usage(capsys: pytest.CaptureFixture[str]) -> None:
    """The subcommand parser shows the shared usage text and stops."""
    assert _run("sync", "--help") == 0
    assert capsys.readouterr().out.startswith("usage: nucleus cloud ")


def test_sync_rejects_an_unknown_argument(
    capsys: pytest.CaptureFixture[str], repo: Path, host: None
) -> None:
    """An unknown token aborts before any tree is unlocked."""
    assert _run("sync", "--force") == 1
    assert capsys.readouterr().err == (
        "cloud: error: unsupported argument '--force'\n" + usage.TEXT
    )


def test_sync_requires_a_replica_id_value(
    capsys: pytest.CaptureFixture[str], repo: Path, host: None
) -> None:
    """A value flag at the end of the line is a caller mistake."""
    assert _run("sync", "--replica-id") == 1
    assert capsys.readouterr().err == "cloud: error: --replica-id requires a value\n"


def test_sync_requires_a_repo_root_value(
    capsys: pytest.CaptureFixture[str], repo: Path, host: None
) -> None:
    """Both spellings of the value flag refuse an empty value."""
    assert _run("sync", "--repo-root") == 1
    assert capsys.readouterr().err == "cloud: error: --repo-root requires a value\n"
    assert _run("sync", "--repo-root=") == 1
    assert (
        capsys.readouterr().err
        == "cloud: error: --repo-root requires a non-empty value\n"
    )


def test_sync_reports_a_missing_users_root(
    capsys: pytest.CaptureFixture[str], repo: Path, host: None
) -> None:
    """A checkout without ``src/users`` has no replicas to sync."""
    users_root = repo / "src" / "users"
    for child in users_root.iterdir():
        (users_root / child.name / "cloud-drives.json").unlink()
        (users_root / child.name / "profile.json").unlink()
        (users_root / child.name).rmdir()
    users_root.rmdir()
    assert _run("sync") == 1
    assert (
        "cloud: error: users registry root not found at "
        f"{repo / 'src' / 'users'}\n" in capsys.readouterr().err
    )


def test_sync_reports_no_enabled_replicas(
    capsys: pytest.CaptureFixture[str],
    repo: Path,
    host: None,
    runner: Runner,
) -> None:
    """A registry whose replicas are disabled has nothing to sync."""
    set_registry(repo, _replicas({"id": "GD", "enable": False, "localPath": "x"}))
    assert _run("sync") == 0
    assert capsys.readouterr().out == "cloud: no enabled replicas for user 'tester'\n"


def test_sync_runs_the_pull_and_locks_the_tree_again(
    capsys: pytest.CaptureFixture[str],
    repo: Path,
    host: None,
    home: Path,
    runner: Runner,
    posix_platform: None,
) -> None:
    """The tree is unlocked, synced, then locked read-only between runs."""
    runner.rule(("rclone", "sync"), out="")
    assert _run("sync", "--replica-id", "GoogleDrive") == 0
    tree = str(home / "clouds" / "GoogleDrive")
    assert (home / "clouds" / "GoogleDrive").is_dir()
    assert runner.ran("chmod", "u+w", tree)
    assert runner.ran("rclone", "sync", "GoogleDrive:/", tree, "--log-level", "ERROR")
    assert runner.ran("chmod", "-R", "a-w", tree)
    assert capsys.readouterr().out == (
        f"cloud: [Google Drive] pull GoogleDrive:/ -> {tree}\n"
        "cloud: completed successfully\n"
    )


def test_sync_orders_the_lock_after_the_transfer(
    capsys: pytest.CaptureFixture[str],
    repo: Path,
    host: None,
    home: Path,
    runner: Runner,
    posix_platform: None,
) -> None:
    """The read-only invariant is restored only once rclone has finished."""
    runner.rule(("rclone", "sync"), out="")
    assert _run("sync", "--replica-id", "GoogleDrive") == 0
    capsys.readouterr()
    sync_index = next(
        index
        for index, call in enumerate(runner.calls)
        if call[:2] == ("rclone", "sync")
    )
    lock_index = next(
        index
        for index, call in enumerate(runner.calls)
        if call == ("chmod", "-R", "a-w", str(home / "clouds" / "GoogleDrive"))
    )
    assert lock_index > sync_index


def test_sync_dry_run_reports_the_transfer_without_running_it(
    capsys: pytest.CaptureFixture[str],
    repo: Path,
    host: None,
    home: Path,
    runner: Runner,
    posix_platform: None,
) -> None:
    """A dry run still creates the tree, as the shell's ``mkdir -p`` did."""
    runner.rule(("rclone", "sync"), out="")
    assert _run("sync", "--replica-id", "GoogleDrive", "--dry-run") == 0
    tree = home / "clouds" / "GoogleDrive"
    captured = capsys.readouterr()
    assert tree.is_dir()
    assert (
        f"cloud: [dry-run] unlock replica tree {tree} (owner write for sync run)\n"
        in captured.out
    )
    assert (
        f"cloud: [dry-run] would run: rclone sync GoogleDrive:/ {tree} "
        "--log-level ERROR --exclude *.tmp\n" in captured.out
    )
    assert (
        f"cloud: [dry-run] lock replica tree {tree} (remove write perms)\n"
        in captured.out
    )
    assert not runner.ran("rclone", "sync")
    assert not runner.ran("chmod", "-R", "a-w")


def test_sync_exports_the_managed_passphrase(
    capsys: pytest.CaptureFixture[str],
    repo: Path,
    host: None,
    home: Path,
    runner: Runner,
) -> None:
    """A pass-encrypted rclone config needs ``RCLONE_CONFIG_PASS`` in the child."""
    runner.rule(("rclone", "sync"), out="")
    pass_file = home / "nucleus" / "secrets" / "rclone-config-pass"
    pass_file.parent.mkdir(parents=True)
    pass_file.write_text("s3cret\n", encoding="utf-8")
    assert _run("sync", "--replica-id", "GoogleDrive") == 0
    capsys.readouterr()
    environment = runner.environment("rclone", "sync")
    assert environment is not None
    assert environment["RCLONE_CONFIG_PASS"] == "s3cret"


def test_sync_refuses_an_empty_local_path(
    capsys: pytest.CaptureFixture[str],
    repo: Path,
    host: None,
    runner: Runner,
) -> None:
    """An empty localPath would name $HOME itself, which is then locked read-only."""
    set_registry(repo, _replicas(_drive(localPath="")))
    assert _run("sync") == 1
    captured = capsys.readouterr()
    assert (
        "cloud: error: [Google Drive] replica declares no localPath; sync is refused\n"
        in captured.err
    )
    assert "cloud: error: completed with 1 failure(s)\n" in captured.err
    assert not runner.ran("chmod")
    assert not runner.ran("rclone", "sync")


def test_sync_refuses_an_absolute_local_path(
    capsys: pytest.CaptureFixture[str],
    repo: Path,
    host: None,
    home: Path,
    runner: Runner,
) -> None:
    """An absolute localPath escapes $HOME, so no tree outside it is ever unlocked."""
    escaped = home.parent / "escaped"
    set_registry(repo, _replicas(_drive(localPath=str(escaped))))
    assert _run("sync") == 1
    captured = capsys.readouterr()
    assert (
        f"cloud: error: [Google Drive] localPath '{escaped}' is absolute; "
        "sync is refused\n" in captured.err
    )
    assert "cloud: error: completed with 1 failure(s)\n" in captured.err
    assert not escaped.exists()
    assert not runner.ran("chmod")
    assert not runner.ran("rclone", "sync")


def test_sync_refuses_a_direction_other_than_pull(
    capsys: pytest.CaptureFixture[str],
    repo: Path,
    host: None,
    runner: Runner,
) -> None:
    """A push would overwrite cloud state, so it is a failure, not a warning."""
    assert _run("sync", "--replica-id", "Push") == 1
    captured = capsys.readouterr()
    assert (
        "cloud: warning: [Push] unsupported direction 'push'; "
        "replicas are pull-only by policy\n" in captured.err
    )
    assert "cloud: error: completed with 1 failure(s)\n" in captured.err
    assert not runner.ran("rclone", "sync")


def test_sync_fails_when_a_filters_file_is_missing(
    capsys: pytest.CaptureFixture[str],
    repo: Path,
    host: None,
    home: Path,
    runner: Runner,
    posix_platform: None,
) -> None:
    """A read-only replica with no filters file fails and is re-locked."""
    set_registry(repo, _replicas(_drive(filtersFile="filters.txt")))
    assert _run("sync") == 1
    tree = str(home / "clouds" / "GoogleDrive")
    captured = capsys.readouterr()
    assert (
        f"cloud: warning: filters file '{home / 'filters.txt'}' not found for "
        "replica 'Google Drive'\n" in captured.err
    )
    assert runner.ran("chmod", "-R", "a-w", tree)
    assert not runner.ran("rclone", "sync")
    assert "cloud: error: completed with 1 failure(s)\n" in captured.err


def test_sync_passes_the_provider_excludes(
    capsys: pytest.CaptureFixture[str],
    repo: Path,
    host: None,
    home: Path,
    runner: Runner,
) -> None:
    """A provider without a root filter passes its excludes to rclone."""
    runner.rule(("rclone", "sync"), out="")
    assert _run("sync", "--replica-id", "GoogleDrive") == 0
    capsys.readouterr()
    assert runner.ran(
        "rclone",
        "sync",
        "GoogleDrive:/",
        str(home / "clouds" / "GoogleDrive"),
        "--log-level",
        "ERROR",
        "--exclude",
        "*.tmp",
    )


def test_sync_omits_provider_excludes_for_a_non_root_onedrive(
    capsys: pytest.CaptureFixture[str],
    repo: Path,
    host: None,
    home: Path,
    runner: Runner,
) -> None:
    """The shell's OneDrive branch only ever added filter files, never excludes."""
    runner.rule(("rclone", "sync"), out="")
    set_registry(
        repo,
        _replicas(
            _drive(
                id="OneDrive",
                provider="OneDrive",
                remotePath="Documents",
                localPath="clouds/OneDrive",
                name="OneDrive",
            )
        ),
    )
    assert _run("sync") == 0
    capsys.readouterr()
    assert runner.ran(
        "rclone",
        "sync",
        "OneDrive:Documents",
        str(home / "clouds" / "OneDrive"),
        "--log-level",
        "ERROR",
    )
    assert not runner.ran("rclone", "sync", "OneDrive:Documents", "--exclude")


def test_sync_builds_a_root_filter_for_onedrive_at_the_root(
    capsys: pytest.CaptureFixture[str],
    repo: Path,
    host: None,
    home: Path,
    runner: Runner,
) -> None:
    """A OneDrive mount at ``/`` gets a closed-world filter of proven entries."""
    runner.rule(("rclone", "sync"), out="")
    set_registry(
        repo,
        _replicas(
            _drive(
                id="OneDrive",
                provider="OneDrive",
                localPath="clouds/OneDrive",
                name="OneDrive",
            )
        ),
    )
    tree = home / "clouds" / "OneDrive"
    (tree / "Documents").mkdir(parents=True)
    runner.queue(
        ("rclone", "lsf", "OneDrive:/", "--max-depth", "1", "--dirs-only"),
        [(0, "Photos/\n", "")],
    )
    assert _run("sync") == 0
    calls = runner.argv("rclone", "sync")
    assert calls
    filter_from = calls[0][calls[0].index("--filter-from") + 1]
    assert filter_from != "OneDrive:"
    assert Path(filter_from).is_file()
    assert runner.ran("rm", "-f", filter_from)
    capsys.readouterr()


def test_sync_skips_native_icloud_on_macos(
    capsys: pytest.CaptureFixture[str],
    repo: Path,
    host: None,
    home: Path,
    runner: Runner,
) -> None:
    """The native iCloud sync owns that tree, so the replica links to it instead."""
    runner.rule(("rclone", "sync"), out="")
    native = home / "Library" / "Mobile Documents"
    native.mkdir(parents=True)
    assert _run("sync", "--replica-id", "iCloud") == 0
    assert runner.ran("ln", "-s", str(native), str(home / "clouds" / "iCloud"))
    captured = capsys.readouterr()
    assert (
        f"cloud: [iCloud] linked {home / 'clouds' / 'iCloud'} -> {native}\n"
        in captured.out
    )
    assert (
        "cloud: [iCloud Drive] skipping on macOS (native iCloud handles sync)\n"
        in captured.out
    )
    assert not runner.ran("rclone", "sync")


def test_sync_reports_a_missing_native_icloud_target(
    capsys: pytest.CaptureFixture[str],
    repo: Path,
    host: None,
    home: Path,
    runner: Runner,
) -> None:
    """Without the native directory the link cannot be protected, so the run fails."""
    native = home / "Library" / "Mobile Documents"
    assert _run("sync", "--replica-id", "iCloud") == 1
    captured = capsys.readouterr()
    assert (
        f"cloud: error: [iCloud] native target missing at {native}; "
        "cannot protect iCloudReplica symlink\n" in captured.err
    )
    assert "cloud: error: completed with 1 failure(s)\n" in captured.err
    assert "skipping on macOS" not in captured.out


def test_an_already_linked_icloud_replica_is_accepted(
    capsys: pytest.CaptureFixture[str],
    repo: Path,
    host: None,
    home: Path,
    runner: Runner,
) -> None:
    """A link that reaches native storage is kept, whatever target text it stores."""
    native = home / "Library" / "Mobile Documents"
    native.mkdir(parents=True)
    replica = home / "clouds" / "iCloud"
    replica.parent.mkdir()
    replica.symlink_to(
        Path("..") / "Library" / "Mobile Documents", target_is_directory=True
    )
    assert _run("sync", "--replica-id", "iCloud") == 0
    assert not runner.ran("ln")
    assert (
        "cloud: [iCloud Drive] skipping on macOS (native iCloud handles sync)\n"
        in capsys.readouterr().out
    )


def test_sync_reports_a_foreign_symlink_target(
    capsys: pytest.CaptureFixture[str],
    repo: Path,
    host: None,
    home: Path,
    runner: Runner,
) -> None:
    """A link to somewhere else is not replaced silently."""
    native = home / "Library" / "Mobile Documents"
    native.mkdir(parents=True)
    (home / "clouds").mkdir()
    (home / "clouds" / "iCloud").symlink_to(home / "elsewhere")
    assert _run("sync", "--replica-id", "iCloud") == 1
    assert (
        f"cloud: error: [iCloud] {home / 'clouds' / 'iCloud'} must symlink to "
        f"{native} (found {(home / 'elsewhere').resolve()}); "
        "fix manually and re-run sync\n" in capsys.readouterr().err
    )


def test_sync_reads_the_repo_root_flag(
    capsys: pytest.CaptureFixture[str],
    repo: Path,
    host: None,
    runner: Runner,
) -> None:
    """``--repo-root`` selects the checkout the registry comes from."""
    runner.rule(("rclone", "sync"), out="")
    other = repo.parent / "other"
    (other / "src" / "users").mkdir(parents=True)
    set_registry(
        other, _replicas({"id": "GoogleDrive", "enable": True, "localPath": "x"})
    )
    assert _run("sync", "--repo-root", str(other)) == 0
    capsys.readouterr()
    assert runner.ran("rclone", "sync")


def test_sync_locks_a_windows_tree_with_a_deny_acl(
    capsys: pytest.CaptureFixture[str],
    repo: Path,
    host: None,
    home: Path,
    runner: Runner,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Windows has no mode bits, so the tree is locked with icacls and attrib."""
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setenv("USERDOMAIN", "DOMAIN")
    monkeypatch.setenv("USERNAME", "tester")
    tree = str(home / "clouds" / "GoogleDrive")
    principal = "DOMAIN\\tester"
    runner.rule(("icacls.exe",))
    runner.rule(("attrib.exe",))
    runner.rule(("rclone", "sync"), out="")
    assert _run("sync", "--replica-id", "GoogleDrive") == 0
    capsys.readouterr()
    assert runner.ran("icacls.exe", tree, "/remove:d", principal, "/T", "/C")
    assert runner.ran(
        "icacls.exe", tree, "/deny", f"{principal}:(WD,AD,DC,D,WA,WEA)", "/T", "/C"
    )
    wildcard = str(home / "clouds" / "GoogleDrive" / "*")
    assert runner.ran("attrib.exe", "-R", wildcard, "/S", "/D")
    assert runner.ran("attrib.exe", "+R", wildcard, "/S", "/D")
    assert not runner.ran("chmod")


def test_sync_windows_dry_run_names_the_acl_lock_and_unlock(
    capsys: pytest.CaptureFixture[str],
    repo: Path,
    host: None,
    home: Path,
    runner: Runner,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The dry run names the ACL steps it would take, and takes none of them."""
    monkeypatch.setattr(sys, "platform", "win32")
    runner.rule(("rclone", "sync"), out="")
    assert _run("sync", "--replica-id", "GoogleDrive", "--dry-run") == 0
    tree = home / "clouds" / "GoogleDrive"
    captured = capsys.readouterr()
    assert (
        f"cloud: [dry-run] unlock replica tree {tree} "
        "(remove deny + clear read-only attributes)\n" in captured.out
    )
    assert (
        f"cloud: [dry-run] lock replica tree {tree} (deny write/create/delete)\n"
        in captured.out
    )
    assert not runner.ran("icacls.exe")
    assert not runner.ran("attrib.exe")
