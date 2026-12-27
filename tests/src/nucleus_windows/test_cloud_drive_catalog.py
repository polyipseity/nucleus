"""The cloud mounts: their directories, argument list, and generated wrapper."""

from pathlib import Path

import pytest

from nucleus_windows import cloud_drive_catalog, scheduled_tasks

"""Public API of this module."""
__all__: tuple[str, ...] = ()


class _Fakes:
    """Every effect the convergence needs, over a real temporary tree."""

    def __init__(self) -> None:
        """Start with nothing recorded."""
        self.tasks: list[str] = []
        self.written: list[tuple[str, str]] = []

    def effects(self) -> cloud_drive_catalog._Effects:
        """Return the effects bound to these fakes."""
        return cloud_drive_catalog._Effects(
            instance=lambda folder, name: f"{folder}{name}",
            run_task=self.run_task,
            write=self.write,
        )

    def run_task(self, script: str) -> None:
        """Record the task program."""
        self.tasks.append(script)

    def write(self, path, content: str) -> None:
        """Record the write and perform it."""
        self.written.append((str(path), content))
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)


def _mount(
    *,
    provider: str = "",
    icloud_service: str = "drive",
    read_write: bool = True,
    extra_args: tuple[str, ...] = (),
) -> cloud_drive_catalog.Mount:
    """Return a mount carrying the defaults under test."""
    return cloud_drive_catalog.Mount(
        identifier="icloud",
        path=Path("/mnt/icloud"),
        remote_name="icloud",
        provider=provider,
        icloud_service=icloud_service,
        read_write=read_write,
        extra_args=extra_args,
    )


def _wrapper(*, password_file: Path | None) -> str:
    """Return a wrapper with every value under test held constant."""
    return cloud_drive_catalog.wrapper(
        instance="i",
        rclone_dir=Path("/r"),
        runner=Path("/python-handover.ps1"),
        repo_root=Path("/repo"),
        mount_point=Path("/m"),
        remote_spec="r:/",
        arguments=(),
        log_file=Path("/log"),
        stdout_log=Path("/out"),
        stderr_log=Path("/err"),
        password_file=password_file,
    )


def test_the_base_arguments_are_the_five_injected_flags():
    """The five base flags travel verbatim, so mount behaviour is unchanged."""
    assert (
        cloud_drive_catalog.arguments(_mount()) == cloud_drive_catalog._BASE_ARGUMENTS
    )


def test_a_read_only_mount_adds_the_flag():
    """Only a false ``readWrite`` changes the argument list."""
    assert "--read-only" in cloud_drive_catalog.arguments(_mount(read_write=False))
    assert "--read-only" not in cloud_drive_catalog.arguments(_mount(read_write=True))


def test_an_icloud_mount_names_its_service():
    """The iCloud service is passed per mount, so the entry decides."""
    arguments = cloud_drive_catalog.arguments(
        _mount(provider="iCloud", icloud_service="photos")
    )
    assert arguments[-2:] == ("--iclouddrive-service", "photos")


def test_extra_arguments_are_appended_verbatim():
    """Declared extras follow everything this step injects."""
    arguments = cloud_drive_catalog.arguments(_mount(extra_args=("--volname", "a b")))
    assert arguments[-2:] == ("--volname", "a b")


def test_a_mount_defaults_to_enabled_and_a_replica_to_disabled(tmp_path):
    """A mount the watchdog expects is kept when ``enable`` is omitted."""
    mounts, replicas = cloud_drive_catalog.catalog(
        tmp_path,
        {
            "mounts": [{"id": "m", "localPath": "m", "remoteName": "r"}],
            "replicas": [{"id": "r", "localPath": "r"}],
        },
        logs=tmp_path,
    )
    assert [mount.identifier for mount in mounts] == ["m"]
    assert replicas == ()


def test_a_mount_without_a_remote_name_is_an_error(tmp_path):
    """A mount cannot be wired without a remote."""
    with pytest.raises(cloud_drive_catalog.CloudDriveError, match="no remoteName"):
        cloud_drive_catalog.catalog(
            tmp_path, {"mounts": [{"id": "m", "localPath": "m"}]}, logs=tmp_path
        )


def test_the_wrapper_escapes_apostrophes():
    """A profile like O'Brien must not end a single-quoted literal early."""
    text = cloud_drive_catalog.wrapper(
        instance="i",
        rclone_dir="/r",
        runner="/python-handover.ps1",
        repo_root="/repo",
        mount_point="/mnt/O'Brien",
        remote_spec="r:/",
        arguments=(),
        log_file="/log",
        stdout_log="/out",
        stderr_log="/err",
        password_file=None,
    )
    assert "O''Brien" in text


def test_the_wrapper_emits_the_password_only_when_the_file_exists(tmp_path):
    """An absent password file never exports an empty password."""
    without = _wrapper(password_file=None)
    with_password = _wrapper(password_file=tmp_path / "pass")
    assert "RCLONE_CONFIG_PASS" not in without
    assert "RCLONE_CONFIG_PASS" in with_password


def test_an_argument_with_spaces_stays_one_element():
    """The runner takes a real string[], so a label is never re-split."""
    text = cloud_drive_catalog.wrapper(
        instance="i",
        rclone_dir="/r",
        runner="/python-handover.ps1",
        repo_root="/repo",
        mount_point="/m",
        remote_spec="r:/",
        arguments=("--volname", "my drive"),
        log_file="/log",
        stdout_log="/out",
        stderr_log="/err",
        password_file=None,
    )
    assert (
        "@('daemon', 'rclone-mount', 'mount', 'i', '/log', '/m', 'r:/', '--volname', 'my drive')"
        in text
    )


def test_the_wrapper_hands_the_mount_to_the_python_owner() -> None:
    """The task body binds the environment, then hands the argv to nucleus_svc."""
    text = _wrapper(password_file=None)
    assert f". '{Path('/python-handover.ps1')}'" in text
    assert "Invoke-NucleusPythonHandover -Command 'svc' -Module 'nucleus_svc'" in text
    assert f"-RepoRoot '{Path('/repo')}'" in text


def test_the_wrapper_prepends_the_rclone_directory_with_a_separator() -> None:
    """The rclone directory is prepended as one quoted element carrying its separator."""
    text = _wrapper(password_file=None)
    assert f"$env:PATH = '{Path('/r')};' + $env:PATH" in text


def test_enabled_creates_directories_and_registers_each_mount(tmp_path):
    """Every enabled mount gets a directory, a wrapper, and a task."""
    fakes = _Fakes()
    cloud_drive_catalog.converge(
        tmp_path,
        {"mounts": [{"id": "m", "localPath": "mnt", "remoteName": "r"}]},
        tmp_path / "repo",
        tmp_path / "rclone",
        logs=tmp_path / "logs",
        cloud_drive_dir=tmp_path / "cd",
        effects=fakes.effects(),
    )
    assert (tmp_path / "mnt").is_dir()
    assert len(fakes.tasks) == 1
    assert "Register-ScheduledTask" in fakes.tasks[0]


def test_an_occupied_mount_path_is_an_error(tmp_path):
    """A file where a mount directory belongs stops the apply."""
    (tmp_path / "mnt").write_text("x")
    with pytest.raises(
        cloud_drive_catalog.CloudDriveError, match="not a managed directory"
    ):
        cloud_drive_catalog.converge(
            tmp_path,
            {"mounts": [{"id": "m", "localPath": "mnt", "remoteName": "r"}]},
            tmp_path / "repo",
            tmp_path / "rclone",
            logs=tmp_path / "logs",
            cloud_drive_dir=tmp_path / "cd",
            effects=_Fakes().effects(),
        )


def test_the_task_program_unregisters_before_registering(tmp_path):
    """A stale task is removed first, so the id stays stable."""
    script = scheduled_tasks.mount_task_script(
        "NucleusCloudMount-m", tmp_path / "w.ps1", cloud_drive_catalog._TASK_PATH
    )
    assert script.index("Unregister") < script.index("Register-ScheduledTask")


def test_the_task_program_escapes_a_wrapper_path_apostrophe(tmp_path):
    """A profile path with an apostrophe must not end the task argument literal."""
    script = scheduled_tasks.mount_task_script(
        "NucleusCloudMount-m",
        tmp_path / "O'Brien" / "w.ps1",
        cloud_drive_catalog._TASK_PATH,
    )
    assert "O''Brien" in script


def test_a_failed_registration_is_a_cloud_drive_error(tmp_path, monkeypatch):
    """A non-zero Task Scheduler exit surfaces as the mount step's own error."""

    def fail(_script: str, **_kwargs: object) -> None:
        """Fail every task registration with a fixed scheduler status."""
        raise scheduled_tasks.ScheduledTaskError(5, "denied")

    monkeypatch.setattr(scheduled_tasks, "run", fail)
    with pytest.raises(
        cloud_drive_catalog.CloudDriveError,
        match=r"failed to register the mount task \(exit 5\): denied",
    ):
        cloud_drive_catalog.converge(
            tmp_path,
            {"mounts": [{"id": "m", "localPath": "mnt", "remoteName": "r"}]},
            tmp_path / "repo",
            tmp_path / "rclone",
            logs=tmp_path / "logs",
            cloud_drive_dir=tmp_path / "cd",
        )
