"""Unit tests for the registry projections and the mount helpers."""

from pathlib import Path

import pytest

from nucleus.core import services
from nucleus_cloud import console, mounts, registry

"""Public API of this test module (empty)."""
__all__ = ()


def test_instance_suffix_strips_the_service_prefix_and_unit_suffix() -> None:
    """The suffix is what the mount manifest keys on, so the strip is exact."""
    entry = {"service": "local.cloud-mount."}
    assert services.instance_suffix(entry, "local.cloud-mount.iCloud") == "iCloud"
    assert services.instance_suffix(entry, "cloud-mount-iCloud.service") == (
        "cloud-mount-iCloud"
    )


def test_instance_suffix_keeps_a_label_without_the_prefix() -> None:
    """A label that does not carry the prefix is its own suffix."""
    assert services.instance_suffix({"service": "local."}, "other.label") == (
        "other.label"
    )
    assert services.instance_suffix({}, "cloud-mount-iCloud") == "cloud-mount-iCloud"
    assert (
        services.instance_suffix({"service": 3}, "cloud-mount-iCloud")
        == "cloud-mount-iCloud"
    )


def test_instance_suffix_reads_a_windows_path_separator() -> None:
    """The suffix is stripped through the last ``/`` or ``\\``."""
    entry = {"service": "cloud-mount."}
    assert services.instance_suffix(entry, "\\Tasks\\cloud-mount.iCloud") == "iCloud"


def test_mount_point_resolves_through_the_shared_instance_suffix() -> None:
    """The cloud caller maps an instance id to its mount through the shared rule."""
    entry = {"service": "cloud-mount."}
    declared = ({"id": "iCloud", "localPath": "clouds/iCloud"},)
    home = Path("/h")
    for label in (
        "cloud-mount.iCloud",
        "cloud-mount.iCloud.service",
        "\\Tasks\\cloud-mount.iCloud",
    ):
        assert mounts.mount_point(entry, declared, label, home) == (
            f"{home}/clouds/iCloud"
        )


def test_mount_point_joins_the_home_directory() -> None:
    """``<home>/<localPath>`` is the one spelling the mount wrapper sees.

    WHY ``str(home)``: the home is spelled as the host spells it, and the
    declared path is appended with the forward slash the wrapper reads.
    """
    entry = {"service": "local.cloud-mount."}
    declared = ({"id": "iCloud", "localPath": "clouds/iCloud"},)
    home = Path("/h")
    point = mounts.mount_point(entry, declared, "local.cloud-mount.iCloud", home)
    assert point == f"{home}/clouds/iCloud"


def test_mount_point_is_empty_for_an_empty_or_non_string_local_path() -> None:
    """An empty path names no mount point, and a non-string never becomes one."""
    entry = {"service": "local.cloud-mount."}
    assert (
        mounts.mount_point(
            entry,
            ({"id": "Empty", "localPath": ""},),
            "local.cloud-mount.Empty",
            Path("/h"),
        )
        == ""
    )
    assert (
        mounts.mount_point(
            entry, ({"id": "Num", "localPath": 3},), "local.cloud-mount.Num", Path("/h")
        )
        == ""
    )


def test_mount_point_skips_a_non_string_path_for_a_later_string() -> None:
    """``jq`` collected the first *string* ``localPath``, not the first entry."""
    entry = {"service": "local.cloud-mount."}
    declared = (
        {"id": "Dup", "localPath": 3},
        {"id": "Dup", "localPath": "clouds/Dup"},
    )
    home = Path("/h")
    point = mounts.mount_point(entry, declared, "local.cloud-mount.Dup", home)
    assert point == f"{home}/clouds/Dup"


def test_tail_lines_drops_an_unterminated_final_line(tmp_path: Path) -> None:
    """``jq -Rsc 'split("\\n")[:-1]'`` always drops the last element."""
    path = tmp_path / "mount.log"
    try:
        path.write_text("one\ntwo\n", encoding="utf-8")
        assert mounts.tail_lines(path) == ("one", "two")
        path.write_text("one\ntwo", encoding="utf-8")
        assert mounts.tail_lines(path) == ("one",)
    finally:
        path.unlink(missing_ok=True)


def test_tail_text_keeps_the_last_twenty_lines_and_their_endings(
    tmp_path: Path,
) -> None:
    """The text surface prints what ``tail -n 20`` printed."""
    path = tmp_path / "mount.log"
    try:
        path.write_text("".join(f"line{n}\n" for n in range(25)), encoding="utf-8")
        text = mounts.tail_text(path)
        assert text.splitlines()[0] == "line5"
        assert len(text.splitlines()) == 20
        assert text.endswith("line24\n")
    finally:
        path.unlink(missing_ok=True)


def test_tail_text_is_empty_for_a_missing_file() -> None:
    """A log that does not exist yet has no lines."""
    assert mounts.tail_text(Path("/nonexistent/mount.log")) == ""
    assert mounts.tail_lines(Path("/nonexistent/mount.log")) == ()


def test_display_names_keep_the_first_entry_per_remote(host: None) -> None:
    """``unique_by`` sorted by remote and kept the first of each run."""
    document = {
        "tester": {
            "cloudDrives": {
                "mounts": [{"remoteName": "iCloud", "name": "Mount Name"}],
                "replicas": [{"remoteName": "iCloud", "name": "Replica Name"}],
            }
        }
    }
    assert registry.display_names(document) == (("iCloud", "Mount Name"),)


def test_enabled_mount_rows_skip_disabled_and_anonymous_mounts(
    host: None,
) -> None:
    """Only an enabled mount that names a remote becomes a service id."""
    document = {
        "tester": {
            "cloudDrives": {
                "mounts": [
                    {"id": "On", "remoteName": "One"},
                    {"id": "Off", "remoteName": "Two", "enable": False},
                    {"id": "NoRemote"},
                    {"remoteName": "NoId"},
                    {"id": "Truthy", "remoteName": "Three", "enable": "yes"},
                ]
            }
        }
    }
    assert registry.enabled_mount_rows(document) == (("On", "One"),)


def test_replica_gc_returns_nothing_for_an_unknown_provider(host: None) -> None:
    """A provider with no replica-gc block contributes no entries."""
    document = {"tester": {"cloudDrives": {"replicaGc": {"GoogleDrive": {}}}}}
    assert registry.replica_gc(document, "tester", "OneDrive", "files") == ()
    assert registry.replica_gc(document, "tester", "GoogleDrive", "files") == ()


def test_replica_gc_returns_the_declared_words(host: None) -> None:
    """A declared field comes back as its declared words."""
    document = {
        "tester": {
            "cloudDrives": {
                "replicaGc": {"OneDrive": {"files": [".DS_Store", "Thumbs.db"]}}
            }
        }
    }
    assert registry.replica_gc(document, "tester", "OneDrive", "files") == (
        ".DS_Store",
        "Thumbs.db",
    )


def test_words_splits_on_whitespace(host: None) -> None:
    """Whitespace separates the query output's words."""
    assert registry.words([".DS_Store", "two words"]) == (".DS_Store", "two", "words")
    assert registry.words([]) == ()


def test_icloud_service_defaults_to_drive(host: None) -> None:
    """No iCloud entry for the remote means the default service."""
    assert registry.icloud_service({}, "iCloud") == "drive"


def test_icloud_service_reports_an_ambiguous_configuration(
    capsys: pytest.CaptureFixture[str], host: None
) -> None:
    """Two services for one remote cannot seed a fresh rclone config."""
    document = {
        "tester": {
            "cloudDrives": {
                "mounts": [
                    {"remoteName": "iCloud", "provider": "iCloud", "iCloudService": "a"}
                ],
                "replicas": [
                    {"remoteName": "iCloud", "provider": "iCloud", "iCloudService": "b"}
                ],
            }
        }
    }
    assert registry.icloud_service(document, "iCloud") == "drive"
    assert "multiple iCloud services are configured" in capsys.readouterr().err


def test_load_reports_a_missing_users_root(tmp_path: Path) -> None:
    """A checkout without ``src/users`` must not read as an empty registry."""
    with pytest.raises(console.CloudError, match="users root not found"):
        registry.load(tmp_path)


def test_load_reports_a_domain_file_that_is_not_an_object(tmp_path: Path) -> None:
    """A broken domain file is reported, never read as an absent one."""
    directory = tmp_path / "src" / "users" / "tester"
    directory.mkdir(parents=True)
    (directory / "jellyfin.json").write_text("[1]", encoding="utf-8")
    with pytest.raises(console.CloudError, match="must hold a JSON object"):
        registry.load(tmp_path)
