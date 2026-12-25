"""Pin prefix-match service instance resolution."""

import json
from collections.abc import Mapping, Sequence
from pathlib import Path

import pytest

from nucleus.core import process, services, stream, users
from nucleus.core.jsonio import JSON
from nucleus_svc import entries
from nucleus_svc.service_instance import (
    ServiceInstanceError,
    configured_instance_list,
    instance_host_entry,
    instance_id,
    instance_id_prefix,
    mount_enabled,
    prefix_instance_list,
    scheduled_tasks,
)

"""Public API of this test module (empty)."""
__all__ = ()

"""The Windows ``cloud-drive`` host entry: the folder and the task-name prefix."""
_MOUNT_ENTRY: Mapping[str, JSON] = {
    "type": "windows-schtask",
    "prefixMatch": True,
    "service": "NucleusCloudMount-",
    "taskPath": "\\NucleusCloudMount",
    "scope": "user",
}

"""The mounted user-registry fixture, whose mounts are the three defaults."""
_FIXTURE_REPO = Path(__file__).resolve().parents[2] / "fixtures" / "user-registry"

"""The instance ids the fixture's three mounts declare for :data:`_MOUNT_ENTRY`."""
_FIXTURE_MOUNTS = (
    "\\NucleusCloudMount\\NucleusCloudMount-GoogleDrive",
    "\\NucleusCloudMount\\NucleusCloudMount-OneDrive",
    "\\NucleusCloudMount\\NucleusCloudMount-iCloud",
)


def _repo(tmp_path: Path, mounts: str) -> Path:
    """Write a checkout whose default declares ``mounts`` and return its root.

    The assembly skips ``default`` itself, so the checkout needs one real user
    for the default's mount manifest to reach.
    """
    root = tmp_path / "repo"
    default = root / "src" / "users" / "default"
    default.mkdir(parents=True)
    (default / "cloud-drives.json").write_text(mounts, encoding="utf-8")
    (root / "src" / "users" / "test-user").mkdir()
    return root


def test_the_id_joins_the_task_folder_and_the_task_name() -> None:
    """A folder-qualified task carries its folder in the id."""
    assert instance_id("\\NucleusCloudMount", "NucleusCloudMount-work") == (
        "\\NucleusCloudMount\\NucleusCloudMount-work"
    )


def test_a_root_folder_task_keeps_its_bare_name() -> None:
    """The root folder contributes no separator, so the id stays a bare name."""
    assert instance_id("", "NucleusCamillaDSP") == "NucleusCamillaDSP"
    assert instance_id("\\", "NucleusCamillaDSP") == "NucleusCamillaDSP"


def test_a_folder_ending_with_its_separator_is_normalized() -> None:
    """``Get-ScheduledTask`` reports a trailing separator that must not double."""
    assert instance_id("\\NucleusCloudMount\\", "NucleusCloudMount-work") == (
        "\\NucleusCloudMount\\NucleusCloudMount-work"
    )


def test_the_id_prefix_combines_the_folder_with_the_service_prefix() -> None:
    """The registry splits the full id in two, so the prefix rejoins both."""
    assert instance_id_prefix(_MOUNT_ENTRY) == "\\NucleusCloudMount\\NucleusCloudMount-"


def test_the_id_prefix_is_bare_when_the_entry_declares_no_folder() -> None:
    """An entry without ``taskPath`` names root-folder tasks."""
    entry: Mapping[str, JSON] = {
        "type": "windows-schtask",
        "prefixMatch": True,
        "service": "NucleusCloudMount-",
    }
    assert instance_id_prefix(entry) == "NucleusCloudMount-"


def test_the_id_prefix_normalizes_a_folder_that_ends_with_a_separator() -> None:
    """A trailing separator in the registry does not change the prefix."""
    entry: Mapping[str, JSON] = {
        **_MOUNT_ENTRY,
        "taskPath": "\\NucleusCloudMount\\",
    }
    assert instance_id_prefix(entry) == "\\NucleusCloudMount\\NucleusCloudMount-"


def test_an_entry_without_a_service_prefix_is_an_error_naming_its_type() -> None:
    """A prefix-match entry with no prefix cannot name any instance."""
    with pytest.raises(ServiceInstanceError) as raised:
        instance_id_prefix({"type": "windows-schtask", "prefixMatch": True})
    assert str(raised.value) == (
        "Get-NucleusInstanceIdPrefix: host entry has no service prefix "
        "(type 'windows-schtask')"
    )


def test_the_suffix_strips_the_folder_the_prefix_and_the_unit_suffix() -> None:
    """The suffix is the mount id that names the instance's runtime state."""
    assert (
        services.instance_suffix(
            _MOUNT_ENTRY, "\\NucleusCloudMount\\NucleusCloudMount-iCloud"
        )
        == "iCloud"
    )


def test_the_suffix_handles_a_root_folder_id() -> None:
    """A bare id still loses the declared prefix."""
    assert (
        services.instance_suffix(_MOUNT_ENTRY, "NucleusCloudMount-iCloud") == "iCloud"
    )


def test_the_suffix_drops_a_systemd_unit_suffix() -> None:
    """The unit type is the supervisor's, never part of the instance name."""
    entry: Mapping[str, JSON] = {
        "type": "nixos-systemctl",
        "prefixMatch": True,
        "service": "cloud-mount-",
        "scope": "user",
    }
    assert services.instance_suffix(entry, "cloud-mount-iCloud.service") == "iCloud"


def test_the_suffix_keeps_a_base_name_that_lacks_the_prefix() -> None:
    """An unrelated id is not truncated; only a matching prefix is removed."""
    assert (
        services.instance_suffix(_MOUNT_ENTRY, "\\NucleusCloudMount\\OtherTask")
        == "OtherTask"
    )


def test_the_suffix_of_a_path_separated_id_keeps_only_the_last_segment() -> None:
    """Both separators split a segment."""
    assert (
        services.instance_suffix({}, "/run/user/1000/cloud-mount-iCloud")
        == "cloud-mount-iCloud"
    )


def test_the_instance_entry_points_at_the_concrete_scheduled_task() -> None:
    """A scheduled task is identified by its folder, so ``taskPath`` carries the id."""
    entry = instance_host_entry(
        _MOUNT_ENTRY, "\\NucleusCloudMount\\NucleusCloudMount-work"
    )
    assert entry["type"] == "windows-schtask"
    assert entry["taskPath"] == "\\NucleusCloudMount\\NucleusCloudMount-work"
    assert entry["scope"] == "user"


def test_the_instance_entry_drops_prefix_match() -> None:
    """The instance is an ordinary service and must not expand again."""
    entry = instance_host_entry(
        _MOUNT_ENTRY, "\\NucleusCloudMount\\NucleusCloudMount-work"
    )
    assert "prefixMatch" not in entry


def test_the_instance_entry_does_not_require_prefix_match() -> None:
    """A host entry without the flag resolves like a prefix-match one."""
    host_entry: Mapping[str, JSON] = {
        "type": "windows-schtask",
        "service": "NucleusCloudMount-",
        "taskPath": "\\NucleusCloudMount",
    }
    entry = instance_host_entry(
        host_entry, "\\NucleusCloudMount\\NucleusCloudMount-work"
    )
    assert entry["taskPath"] == "\\NucleusCloudMount\\NucleusCloudMount-work"
    assert "prefixMatch" not in entry


def test_the_instance_entry_helper_shares_the_entries_implementation() -> None:
    """The pure entry helper lives in ``entries``, and the suffix rule in core services."""
    instance = "\\NucleusCloudMount\\NucleusCloudMount-iCloud"
    assert instance_host_entry(_MOUNT_ENTRY, instance) == entries.instance_entry(
        _MOUNT_ENTRY, instance
    )


def test_the_instance_entry_of_a_non_scheduled_task_carries_the_service_name() -> None:
    """Every other supervisor identifies its unit by ``service``."""
    host_entry: Mapping[str, JSON] = {
        "type": "macos-launchctl",
        "prefixMatch": True,
        "service": "local.cloud-mount.",
        "scope": "user",
    }
    entry = instance_host_entry(host_entry, "local.cloud-mount.iCloud")
    assert entry["service"] == "local.cloud-mount.iCloud"


def test_the_instance_entry_leaves_the_registry_entry_untouched() -> None:
    """The builder returns a new entry, so the registry's own row stays as read."""
    host_entry: Mapping[str, JSON] = {
        "type": "windows-schtask",
        "prefixMatch": True,
        "service": "NucleusCloudMount-",
        "taskPath": "\\NucleusCloudMount",
    }
    instance_host_entry(host_entry, "\\NucleusCloudMount\\NucleusCloudMount-work")
    assert host_entry["taskPath"] == "\\NucleusCloudMount"
    assert host_entry["prefixMatch"] is True


def test_only_tasks_whose_full_id_matches_the_prefix_are_listed() -> None:
    """The match is anchored: a longer sibling name and a foreign folder both miss."""
    tasks = (
        ("\\NucleusCloudMount\\", "NucleusCloudMount-work"),
        ("\\NucleusCloudMount\\", "NucleusCloudMountOther"),
        ("\\NucleusCloudMount\\", "OtherTask"),
        ("\\", "NucleusCamillaDSP"),
    )
    assert prefix_instance_list(_MOUNT_ENTRY, tasks) == (
        "\\NucleusCloudMount\\NucleusCloudMount-work",
    )


def test_no_matching_task_is_an_empty_list_not_an_error() -> None:
    """A prefix-match entry legitimately has no live instance."""
    assert prefix_instance_list(_MOUNT_ENTRY, ()) == ()


def test_matching_ids_are_sorted_and_unique() -> None:
    """``Get-ScheduledTask`` may repeat a task, and callers index the list."""
    tasks = (
        ("\\NucleusCloudMount\\", "NucleusCloudMount-b"),
        ("\\NucleusCloudMount\\", "NucleusCloudMount-a"),
        ("\\NucleusCloudMount\\", "NucleusCloudMount-a"),
    )
    assert prefix_instance_list(_MOUNT_ENTRY, tasks) == (
        "\\NucleusCloudMount\\NucleusCloudMount-a",
        "\\NucleusCloudMount\\NucleusCloudMount-b",
    )


def test_a_prefix_match_entry_of_an_unsupported_type_is_an_error() -> None:
    """Only scheduled tasks have enumerable instances on Windows."""
    entry: Mapping[str, JSON] = {
        "type": "windows-native",
        "prefixMatch": True,
        "service": "ollama",
    }
    with pytest.raises(ServiceInstanceError) as raised:
        prefix_instance_list(entry, ())
    assert str(raised.value) == (
        "Get-NucleusPrefixInstanceList: unsupported type 'windows-native' "
        "for a prefix-match entry"
    )


def test_an_entry_without_a_type_is_an_error() -> None:
    """The type decides how instances are enumerated, so it cannot be guessed."""
    with pytest.raises(ServiceInstanceError) as raised:
        prefix_instance_list({"prefixMatch": True, "service": "NucleusCloudMount-"}, ())
    assert str(raised.value) == (
        "Get-NucleusPrefixInstanceList: host entry has no type"
    )


def test_an_omitted_host_entry_cannot_be_expanded() -> None:
    """``type: omitted`` means the host does not run the service, so nothing enumerates."""
    with pytest.raises(ServiceInstanceError) as raised:
        prefix_instance_list({"type": "omitted", "prefixMatch": True}, ())
    assert str(raised.value) == (
        "Get-NucleusPrefixInstanceList: unsupported type 'omitted' "
        "for a prefix-match entry"
    )


def test_an_empty_host_entry_has_no_prefix_and_no_type() -> None:
    """An absent host entry reports the missing prefix and missing type."""
    with pytest.raises(ServiceInstanceError) as prefix_error:
        instance_id_prefix({})
    assert str(prefix_error.value) == (
        "Get-NucleusInstanceIdPrefix: host entry has no service prefix (type '')"
    )
    with pytest.raises(ServiceInstanceError) as list_error:
        prefix_instance_list({}, ())
    assert str(list_error.value) == (
        "Get-NucleusPrefixInstanceList: host entry has no type"
    )


def _fake_run(monkeypatch: pytest.MonkeyPatch, stdout: str) -> None:
    """Answer every child process with ``stdout`` and a success status."""

    def run(argv: Sequence[str], **kwargs: object) -> process.Completed:
        """Stand in for the scheduler query child."""
        del kwargs
        return process.Completed(
            argv=tuple(argv), returncode=0, stdout=stdout, stderr=""
        )

    monkeypatch.setattr(stream, "run", run)


def test_the_scheduler_query_reports_each_task_folder_and_name(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The one Windows side effect yields the pairs every rule above consumes."""
    stdout = json.dumps(
        [
            {"TaskPath": "\\NucleusCloudMount\\", "TaskName": "NucleusCloudMount-work"},
            {"TaskPath": "\\", "TaskName": "NucleusCamillaDSP"},
        ]
    )
    _fake_run(monkeypatch, stdout)
    assert scheduled_tasks() == (
        ("\\NucleusCloudMount\\", "NucleusCloudMount-work"),
        ("\\", "NucleusCamillaDSP"),
    )


def test_the_scheduler_query_reads_a_single_task_object(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``ConvertTo-Json`` emits a bare object when only one task exists."""
    _fake_run(monkeypatch, json.dumps({"TaskPath": "\\", "TaskName": "OnlyTask"}))
    assert scheduled_tasks() == (("\\", "OnlyTask"),)


def test_the_scheduler_query_without_tasks_reports_none(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An empty task scheduler is an empty answer, not a parse failure."""
    _fake_run(monkeypatch, "")
    assert scheduled_tasks() == ()


def test_the_live_list_queries_the_scheduler_when_no_tasks_are_passed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The default enumeration is the scheduler's own."""
    stdout = json.dumps(
        [
            {"TaskPath": "\\NucleusCloudMount\\", "TaskName": "NucleusCloudMount-work"},
            {"TaskPath": "\\", "TaskName": "NucleusCamillaDSP"},
        ]
    )
    _fake_run(monkeypatch, stdout)
    assert prefix_instance_list(_MOUNT_ENTRY) == (
        "\\NucleusCloudMount\\NucleusCloudMount-work",
    )


def test_an_omitted_enable_key_means_enabled() -> None:
    """The manifest defaults ``enable`` to true, so only an explicit false disables."""
    assert mount_enabled({"id": "NoEnableKey", "remoteName": "x"})


def test_an_explicit_true_is_enabled() -> None:
    """The declared value is read as declared."""
    assert mount_enabled({"id": "On", "enable": True})


def test_an_explicit_false_is_disabled() -> None:
    """Only an explicit false disables the mount."""
    assert not mount_enabled({"id": "Off", "enable": False})


def test_the_configured_ids_derive_from_the_declared_mounts() -> None:
    """A declared mount is expected to run before its task exists."""
    assert configured_instance_list(_MOUNT_ENTRY, repo_root=_FIXTURE_REPO) == (
        _FIXTURE_MOUNTS
    )


def test_the_configured_ids_are_sorted() -> None:
    """Callers index the list, so its order cannot depend on the directory walk."""
    configured = configured_instance_list(_MOUNT_ENTRY, repo_root=_FIXTURE_REPO)
    assert list(configured) == sorted(configured)


def test_a_single_user_record_can_be_selected() -> None:
    """The watchdog reads one user when it was started for one."""
    assert (
        configured_instance_list(
            _MOUNT_ENTRY, username="test-user", repo_root=_FIXTURE_REPO
        )
        == _FIXTURE_MOUNTS
    )


def test_a_user_name_is_matched_case_insensitively() -> None:
    """User names are matched without regard to case."""
    assert (
        configured_instance_list(
            _MOUNT_ENTRY, username="Test-User", repo_root=_FIXTURE_REPO
        )
        == _FIXTURE_MOUNTS
    )


def test_an_unknown_user_declares_no_instance() -> None:
    """A user the registry does not hold contributes nothing."""
    assert (
        configured_instance_list(
            _MOUNT_ENTRY, username="no-such-user", repo_root=_FIXTURE_REPO
        )
        == ()
    )


def test_a_blank_user_name_reads_every_user() -> None:
    """A whitespace-only name selects every user."""
    assert (
        configured_instance_list(_MOUNT_ENTRY, username="  ", repo_root=_FIXTURE_REPO)
        == _FIXTURE_MOUNTS
    )


def test_only_enabled_mounts_that_name_a_remote_are_configured(
    tmp_path: Path,
) -> None:
    """A disabled or remote-less mount is declared but never instantiated."""
    repo = _repo(
        tmp_path,
        json.dumps(
            {
                "mounts": [
                    {"id": "Enabled", "enable": True, "remoteName": "Enabled"},
                    {"id": "Disabled", "enable": False, "remoteName": "Disabled"},
                    {"id": "NoRemote", "enable": True},
                    {"id": "NullRemote", "enable": True, "remoteName": None},
                    {"id": "NoEnableKey", "remoteName": "NoEnableKey"},
                ]
            }
        ),
    )
    assert configured_instance_list(_MOUNT_ENTRY, repo_root=repo) == (
        "\\NucleusCloudMount\\NucleusCloudMount-Enabled",
        "\\NucleusCloudMount\\NucleusCloudMount-NoEnableKey",
    )


def test_a_mount_that_is_not_an_object_is_skipped(tmp_path: Path) -> None:
    """A null entry in the mount list declares no mount."""
    repo = _repo(
        tmp_path,
        json.dumps({"mounts": [None, {"id": "Kept", "remoteName": "Kept"}]}),
    )
    assert configured_instance_list(_MOUNT_ENTRY, repo_root=repo) == (
        "\\NucleusCloudMount\\NucleusCloudMount-Kept",
    )


def test_the_repository_root_defaults_to_the_environment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The watchdog passes no root, so the environment supplies it."""
    monkeypatch.setenv("NUCLEUS_REPO_ROOT", str(_FIXTURE_REPO))
    assert configured_instance_list(_MOUNT_ENTRY) == _FIXTURE_MOUNTS


def test_a_blank_repository_root_in_the_environment_is_unset(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A half-written variable must not resolve to the working directory."""
    monkeypatch.setenv("NUCLEUS_REPO_ROOT", " ")
    with pytest.raises(ServiceInstanceError) as raised:
        configured_instance_list(_MOUNT_ENTRY)
    assert str(raised.value) == (
        "Get-NucleusConfiguredInstanceList: no repository root "
        "(pass -RepoRoot or set NUCLEUS_REPO_ROOT)"
    )


def test_a_repository_without_the_user_tree_is_an_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The Python registry assembly names the tree it could not read."""
    empty = tmp_path / "repo"
    empty.mkdir()
    with pytest.raises(users.RegistryError) as raised:
        configured_instance_list(_MOUNT_ENTRY, repo_root=empty)
    assert str(raised.value) == (f"users root not found: {empty / 'src/users'}")


def test_a_prefix_match_entry_of_an_unsupported_type_cannot_be_configured() -> None:
    """Only scheduled tasks have configured instances on Windows."""
    entry: Mapping[str, JSON] = {
        "type": "windows-native",
        "prefixMatch": True,
        "service": "ollama",
    }
    with pytest.raises(ServiceInstanceError) as raised:
        configured_instance_list(entry, repo_root=_FIXTURE_REPO)
    assert str(raised.value) == (
        "Get-NucleusConfiguredInstanceList: unsupported type 'windows-native' "
        "for a prefix-match entry"
    )


def test_an_omitted_host_entry_configures_no_instance() -> None:
    """``type: omitted`` means the host runs the service nowhere."""
    with pytest.raises(ServiceInstanceError) as raised:
        configured_instance_list({"type": "omitted"}, repo_root=_FIXTURE_REPO)
    assert str(raised.value) == (
        "Get-NucleusConfiguredInstanceList: unsupported type 'omitted' "
        "for a prefix-match entry"
    )


def _fake_run(monkeypatch: pytest.MonkeyPatch, stdout: str) -> None:
    """Answer every child process with ``stdout`` and a success status."""

    def run(argv: Sequence[str], **kwargs: object) -> process.Completed:
        """Stand in for the scheduler query child."""
        del kwargs
        return process.Completed(
            argv=tuple(argv), returncode=0, stdout=stdout, stderr=""
        )

    monkeypatch.setattr(stream, "run", run)
