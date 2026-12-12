"""``cloud reset``: local replica data and rclone cache only."""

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
        "tester": {"cloudDrives": {"mounts": [], "replicas": list(entries)}},
    }


def test_reset_help_prints_the_usage(capsys: pytest.CaptureFixture[str]) -> None:
    """The subcommand parser shows the shared usage text and stops."""
    assert _run("reset", "-h") == 0
    assert capsys.readouterr().out.startswith("usage: nucleus cloud ")


def test_reset_rejects_an_unknown_argument(
    capsys: pytest.CaptureFixture[str], repo: Path, host: None
) -> None:
    """An unknown token aborts before any path is removed."""
    assert _run("reset", "--force") == 1
    captured = capsys.readouterr()
    assert captured.err == (
        "cloud: error: unsupported argument '--force'\n" + usage.TEXT
    )


def test_reset_requires_a_replica_id_value(
    capsys: pytest.CaptureFixture[str], repo: Path, host: None
) -> None:
    """A value flag at the end of the line is a caller mistake."""
    assert _run("reset", "--replica-id") == 1
    assert capsys.readouterr().err == "cloud: error: --replica-id requires a value\n"


def test_reset_requires_a_repo_root_value(
    capsys: pytest.CaptureFixture[str], repo: Path, host: None
) -> None:
    """Both spellings of the value flag refuse an empty value."""
    assert _run("reset", "--repo-root") == 1
    assert capsys.readouterr().err == "cloud: error: --repo-root requires a value\n"
    assert _run("reset", "--repo-root=") == 1
    assert (
        capsys.readouterr().err
        == "cloud: error: --repo-root requires a non-empty value\n"
    )


def test_reset_reports_a_missing_users_root(
    capsys: pytest.CaptureFixture[str], repo: Path, host: None
) -> None:
    """A checkout without ``src/users`` has no replicas to reset."""
    users_root = repo / "src" / "users"
    for child in users_root.iterdir():
        (users_root / child.name / "cloud-drives.json").unlink()
        (users_root / child.name / "profile.json").unlink()
        (users_root / child.name).rmdir()
    users_root.rmdir()
    assert _run("reset") == 1
    assert (
        "cloud: error: users registry root not found at "
        f"{repo / 'src' / 'users'}\n" in capsys.readouterr().err
    )


def test_reset_reports_no_enabled_replicas(
    capsys: pytest.CaptureFixture[str],
    repo: Path,
    host: None,
    runner: Runner,
) -> None:
    """A registry whose replicas are disabled has nothing to reset."""
    set_registry(repo, _replicas({"id": "GD", "enable": False, "localPath": "x"}))
    assert _run("reset") == 0
    assert capsys.readouterr().out == "cloud: no enabled replicas for user 'tester'\n"


def test_reset_dry_run_prints_the_planned_commands(
    capsys: pytest.CaptureFixture[str],
    repo: Path,
    host: None,
    home: Path,
) -> None:
    """A dry run reports each removal and changes nothing."""
    tree = home / "clouds" / "GoogleDrive"
    tree.mkdir(parents=True)
    (tree / "file").write_text("x", encoding="utf-8")
    assert _run("reset", "--dry-run") == 0
    captured = capsys.readouterr()
    assert f"cloud: [dry-run] would run: chmod -R u+w {tree}\n" in captured.out
    assert f"cloud: [dry-run] would run: rm -rf -- {tree}\n" in captured.out
    assert "cloud: completed successfully\n" in captured.out
    assert (tree / "file").is_file()


def test_reset_removes_each_enabled_replica_tree(
    capsys: pytest.CaptureFixture[str],
    repo: Path,
    host: None,
    home: Path,
    runner: Runner,
) -> None:
    """Every enabled replica's tree is unlocked and removed."""
    for relative in ("clouds/GoogleDrive", "clouds/Push"):
        (home / relative).mkdir(parents=True)
    assert _run("reset") == 0
    assert runner.ran("chmod", "-R", "u+w", str(home / "clouds/GoogleDrive"))
    assert runner.ran("rm", "-rf", "--", str(home / "clouds/GoogleDrive"))
    assert runner.ran("rm", "-rf", "--", str(home / "clouds/Push"))
    assert capsys.readouterr().out == "cloud: completed successfully\n"


def test_reset_removes_only_the_icloud_symlink(
    capsys: pytest.CaptureFixture[str],
    repo: Path,
    host: None,
    home: Path,
    runner: Runner,
) -> None:
    """A macOS iCloud Drive replica is a link, so only the link goes."""
    native = home / "Library" / "Mobile Documents"
    native.mkdir(parents=True)
    (home / "clouds").mkdir()
    (home / "clouds" / "iCloud").symlink_to(native)
    assert _run("reset", "--replica-id", "iCloud") == 0
    assert runner.ran("rm", "-f", str(home / "clouds" / "iCloud"))
    assert not runner.ran("rm", "-rf", "--", str(home / "clouds" / "iCloud"))
    assert capsys.readouterr().out == "cloud: completed successfully\n"


def test_reset_leaves_a_non_symlink_icloud_path(
    capsys: pytest.CaptureFixture[str],
    repo: Path,
    host: None,
    home: Path,
    runner: Runner,
) -> None:
    """A real directory where the link belongs is reported, never deleted."""
    (home / "clouds" / "iCloud").mkdir(parents=True)
    assert _run("reset", "--replica-id", "iCloud") == 0
    captured = capsys.readouterr()
    assert (
        "cloud: warning: [iCloud] expected iCloud drive symlink at "
        f"'{home / 'clouds' / 'iCloud'}'; leaving non-symlink path untouched\n"
        in captured.err
    )
    assert not runner.ran("rm")


def test_reset_filters_by_replica_id(
    capsys: pytest.CaptureFixture[str],
    repo: Path,
    host: None,
    home: Path,
    runner: Runner,
) -> None:
    """Only the named replica is reset."""
    for relative in ("clouds/GoogleDrive", "clouds/Push"):
        (home / relative).mkdir(parents=True)
    assert _run("reset", "--replica-id", "Push") == 0
    assert runner.ran("rm", "-rf", "--", str(home / "clouds/Push"))
    assert not runner.ran("rm", "-rf", "--", str(home / "clouds/GoogleDrive"))
    assert capsys.readouterr().out == "cloud: completed successfully\n"


def test_reset_clears_the_rclone_cache_families(
    capsys: pytest.CaptureFixture[str],
    repo: Path,
    host: None,
    home: Path,
    runner: Runner,
) -> None:
    """rclone's sync state is cleared alongside the trees."""
    cache = home / ".cache" / "rclone" / "sync"
    cache.mkdir(parents=True)
    assert _run("reset") == 0
    assert runner.ran("rm", "-rf", "--", str(cache))


def test_reset_counts_failures_and_exits_non_zero(
    capsys: pytest.CaptureFixture[str],
    repo: Path,
    host: None,
    home: Path,
    runner: Runner,
) -> None:
    """A removal that fails is counted, and the run reports it as an error."""
    (home / "clouds" / "GoogleDrive").mkdir(parents=True)
    runner.rule(("rm", "-rf", "--"), code=1, err="rm: cannot remove\n")
    assert _run("reset") == 1
    captured = capsys.readouterr()
    assert "cloud: error: rm: cannot remove\n" in captured.err
    assert "cloud: error: completed with 1 failure(s)\n" in captured.err
    assert "completed successfully" not in captured.out


def test_reset_reads_the_repo_root_flag(
    capsys: pytest.CaptureFixture[str],
    repo: Path,
    host: None,
    runner: Runner,
) -> None:
    """``--repo-root`` selects the checkout the registry comes from."""
    other = repo.parent / "other"
    (other / "src" / "users").mkdir(parents=True)
    set_registry(other, _replicas())
    assert _run("reset", f"--repo-root={other}") == 0
    assert capsys.readouterr().out == "cloud: no enabled replicas for user 'tester'\n"
