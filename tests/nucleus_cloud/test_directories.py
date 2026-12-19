"""Behaviour of the cloud-mount directory step: paths, links, and the blocked report.

Ported from ``tests/scripts/cloud-drives-setup-tests.sh``, which ran the shell
script as a child. Every mount point is a real directory, macOS included, because
rclone stats the mount point before mounting and only creates one while mounting a
volume. The regressions these guard: treating the mount path as a symlink again,
and a re-apply that fails or destroys state it must leave alone (a mounted drive
makes its mount point look occupied, and the leftover symlink of the retired
``/Volumes`` layout must fail loudly with a paste-ready remedy instead of being
followed or deleted).
"""

import json
from collections.abc import Mapping, Sequence
from pathlib import Path

import pytest

from nucleus.core import process
from nucleus_cloud import console, directories

"""Public API of this test module (empty)."""
__all__: tuple[str, ...] = ()

"""The plain mount row the Nix module builds for a declared drive."""
_PLAIN = [{"localPath": "clouds/GoogleDrive"}]

"""The same row with the supervisor label a macOS LaunchAgent carries."""
_LABELED = [
    {
        "localPath": "clouds/GoogleDrive",
        "serviceLabel": "local.cloud-mount.GoogleDrive",
    }
]

"""An empty replica document."""
_NO_REPLICAS: tuple[Mapping[str, object], ...] = ()

"""The command every probe answers through, standing in for ``nucleus svc``."""
_SVC = ("nucleus", "svc")


def _provision(
    home: Path,
    mounts: Sequence[Mapping[str, object]],
    replicas: Sequence[Mapping[str, object]],
    svc: tuple[str, ...] = _SVC,
) -> None:
    """Run the step over the two documents the Nix module would build."""
    directories.provision(
        home,
        directories.parse(json.dumps(mounts), "mounts"),
        directories.parse(json.dumps(replicas), "replicas"),
        svc,
    )


def _records(
    monkeypatch: pytest.MonkeyPatch, blocked: str, klass: str, remedy: str
) -> None:
    """Answer the health probes with the record a previous attempt wrote."""

    def run(argv: tuple[str, ...], **_options: object) -> process.Completed:
        """Answer one health probe as the real command would."""
        answers = {"class": klass, "remedy": remedy}
        stdout = answers[argv[5]] if argv[3] == "field" else blocked
        return process.Completed(argv=argv, returncode=0, stdout=stdout, stderr="")

    monkeypatch.setattr(directories.process, "run", run)


def test_mount_path_is_a_real_directory(tmp_path: Path) -> None:
    """A mount path is created as a directory, never as a link."""
    _provision(tmp_path, _PLAIN, _NO_REPLICAS)
    assert (tmp_path / "clouds/GoogleDrive").is_dir()
    assert not (tmp_path / "clouds/GoogleDrive").is_symlink()


def test_mount_path_is_idempotent(tmp_path: Path) -> None:
    """Re-applying keeps the mount path a real directory."""
    _provision(tmp_path, _PLAIN, _NO_REPLICAS)
    _provision(tmp_path, _PLAIN, _NO_REPLICAS)
    assert (tmp_path / "clouds/GoogleDrive").is_dir()
    assert not (tmp_path / "clouds/GoogleDrive").is_symlink()


def test_mount_path_tolerates_an_occupied_directory(tmp_path: Path) -> None:
    """A mounted drive makes its point look occupied, and occupancy is not this step's check."""
    point = tmp_path / "clouds/GoogleDrive"
    point.mkdir(parents=True)
    (point / "remote-file").write_text("mounted contents\n")
    _provision(tmp_path, _PLAIN, _NO_REPLICAS)
    assert (point / "remote-file").read_text() == "mounted contents\n"


def test_mount_symlink_error_names_target_agent_and_removal(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A leftover mount symlink names its target, its agent, and the removal."""
    point = tmp_path / "clouds/GoogleDrive"
    point.parent.mkdir(parents=True)
    point.symlink_to("/Volumes/nucleus-cloud-GoogleDrive")
    with pytest.raises(console.CloudError):
        _provision(tmp_path, _LABELED, _NO_REPLICAS)
    err = capsys.readouterr().err
    # WHY the stored target: the line quotes the link's own text, and Windows
    # reports an absolute one in its extended-length form.
    assert str(point.readlink()) in err
    assert 'launchctl bootout "gui/$(id -u)/local.cloud-mount.GoogleDrive"' in err
    assert f'rm "{point}"' in err
    assert point.is_symlink()


def test_mount_symlink_without_a_label_keeps_the_generic_remedy(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A symlinked mount path without an agent label keeps the generic message."""
    point = tmp_path / "clouds/GoogleDrive"
    point.parent.mkdir(parents=True)
    point.symlink_to(tmp_path / "elsewhere")
    with pytest.raises(console.CloudError):
        _provision(tmp_path, _PLAIN, _NO_REPLICAS)
    err = capsys.readouterr().err
    assert "fix manually and re-apply" in err
    assert "launchctl" not in err
    assert point.is_symlink()


def test_a_file_at_a_mount_path_is_refused(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A regular file where a directory belongs is reported, not overwritten."""
    point = tmp_path / "clouds/GoogleDrive"
    point.parent.mkdir(parents=True)
    point.write_text("not a directory\n")
    with pytest.raises(console.CloudError):
        _provision(tmp_path, _PLAIN, _NO_REPLICAS)
    assert "exists and is not a directory" in capsys.readouterr().err
    assert point.read_text() == "not a directory\n"


def test_blocked_mount_warns_with_its_remedy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A blocked mount is reported with the remedy, and the step still succeeds."""
    _records(
        monkeypatch,
        blocked="true",
        klass="fskit-provider",
        remedy="stale marker from the pre-rewrite era",
    )
    _provision(tmp_path, _LABELED, _NO_REPLICAS)
    err = capsys.readouterr().err
    assert "cloud-drives (clouds/GoogleDrive): warning" in err
    assert "the last mount attempt was blocked (fskit-provider)" in err
    assert "stale marker from the pre-rewrite era" in err


def test_unblocked_mount_is_silent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A mount without a blocked marker is not reported."""
    _records(monkeypatch, blocked="", klass="", remedy="")
    _provision(tmp_path, _LABELED, _NO_REPLICAS)
    assert "warning" not in capsys.readouterr().err


def test_an_unanswerable_health_probe_is_a_reported_warning(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A command that cannot run is named, and the step still converges the paths."""

    def run(argv: tuple[str, ...], **_options: object) -> process.Completed:
        """Refuse every probe as an unresolvable command would."""
        raise FileNotFoundError(2, "No such file or directory", argv[0])

    monkeypatch.setattr(directories.process, "run", run)
    _provision(
        tmp_path,
        _LABELED,
        _NO_REPLICAS,
        svc=("/nonexistent/nucleus", "svc"),
    )
    err = capsys.readouterr().err
    assert "cannot query the mount health record" in err
    assert "/nonexistent/nucleus" in err
    assert (tmp_path / "clouds/GoogleDrive").is_dir()


def test_replica_directory_is_a_real_directory(tmp_path: Path) -> None:
    """A replica path is created as a real directory."""
    _provision(
        tmp_path,
        [],
        [
            {
                "localPath": "clouds/OneDriveReplica",
                "name": "OneDrive replica",
                "isSpecialICloud": False,
            }
        ],
    )
    replica = tmp_path / "clouds/OneDriveReplica"
    assert replica.is_dir()
    assert not replica.is_symlink()


def test_icloud_replica_links_to_native_storage(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The macOS iCloud replica links to the native CloudDocs area."""
    _provision(
        tmp_path,
        [],
        [
            {
                "localPath": "clouds/iCloudReplica",
                "name": "iCloud",
                "isSpecialICloud": True,
            }
        ],
    )
    replica = tmp_path / "clouds/iCloudReplica"
    assert replica.is_symlink()
    native = tmp_path / "Library/Mobile Documents"
    assert replica.resolve() == native.resolve()
    assert "native iCloud replica path" in capsys.readouterr().out


def test_a_correct_icloud_link_is_left_alone(tmp_path: Path) -> None:
    """Re-applying a link that reaches the native area reports nothing."""
    target = tmp_path / "Library/Mobile Documents"
    replica = tmp_path / "clouds/iCloudReplica"
    replica.parent.mkdir(parents=True)
    # WHY a relative target: a link an operator made by hand stores whatever text
    # it was given, and reaching the native area is what this step owns.
    replica.symlink_to(
        Path("..") / "Library/Mobile Documents", target_is_directory=True
    )
    _provision(
        tmp_path,
        [],
        [
            {
                "localPath": "clouds/iCloudReplica",
                "name": "iCloud",
                "isSpecialICloud": True,
            }
        ],
    )
    assert replica.resolve() == target.resolve()


def test_an_icloud_replica_pointing_elsewhere_is_refused(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A link to anything but native storage is reported, not replaced."""
    replica = tmp_path / "clouds/iCloudReplica"
    replica.parent.mkdir(parents=True)
    replica.symlink_to(tmp_path / "somewhere-else")
    with pytest.raises(console.CloudError):
        _provision(
            tmp_path,
            [],
            [
                {
                    "localPath": "clouds/iCloudReplica",
                    "name": "iCloud",
                    "isSpecialICloud": True,
                }
            ],
        )
    assert "must symlink to" in capsys.readouterr().err
    assert replica.resolve() == (tmp_path / "somewhere-else").resolve()


def test_an_icloud_replica_directory_is_refused(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A real directory where the native link belongs is reported, not deleted."""
    replica = tmp_path / "clouds/iCloudReplica"
    replica.mkdir(parents=True)
    with pytest.raises(console.CloudError):
        _provision(
            tmp_path,
            [],
            [
                {
                    "localPath": "clouds/iCloudReplica",
                    "name": "iCloud",
                    "isSpecialICloud": True,
                }
            ],
        )
    assert "is not the native iCloud symlink" in capsys.readouterr().err
    assert replica.is_dir()
