"""Pin the Windows service entry points and their error statuses."""

from pathlib import Path

import pytest

from nucleus_windows import post_apply, service_entries

"""Public API of this test module (empty)."""
__all__ = ()


"""Every bare switch and the option field it sets."""
_SWITCHES = (
    ("--no-ai-sync", "no_ai_sync"),
    ("--replica-sync", "replica_sync"),
    ("--vm-setup", "vm_setup"),
    ("--no-vm-sync", "no_vm_sync"),
)


def _options(monkeypatch: pytest.MonkeyPatch) -> list[post_apply.Options]:
    """Replace the post-apply sequence with a recorder of its options."""
    recorded: list[post_apply.Options] = []

    def record(
        _repo_root: Path,
        *,
        options: post_apply.Options,
        run: object,
        available: object,
        gc: object,
    ) -> tuple[str, ...]:
        """Record ``options`` and answer no incomplete step."""
        del run, available, gc
        recorded.append(options)
        return ()

    monkeypatch.setattr(post_apply, "post_apply", record)
    return recorded


@pytest.mark.parametrize("flag,attribute", _SWITCHES)
def test_post_apply_accepts_each_bare_switch(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    flag: str,
    attribute: str,
) -> None:
    """Every bare post-apply switch parses at the end without needing a value."""
    recorded = _options(monkeypatch)
    assert service_entries.post_apply_main(("--repo-root", str(tmp_path), flag)) == 0
    assert len(recorded) == 1
    assert getattr(recorded[0], attribute) is True


@pytest.mark.parametrize("flag,attribute", _SWITCHES)
def test_post_apply_switch_does_not_consume_a_following_flag(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    flag: str,
    attribute: str,
) -> None:
    """A bare switch never consumes the flag that follows it as its value."""
    recorded = _options(monkeypatch)
    arguments = (flag, "--repo-root", str(tmp_path))
    assert service_entries.post_apply_main(arguments) == 0
    assert len(recorded) == 1
    assert getattr(recorded[0], attribute) is True


def test_post_apply_accepts_all_bare_switches_together(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every bare switch can appear together on one command line."""
    recorded = _options(monkeypatch)
    arguments = (
        "--repo-root",
        str(tmp_path),
        "--no-ai-sync",
        "--replica-sync",
        "--vm-setup",
        "--no-vm-sync",
    )
    assert service_entries.post_apply_main(arguments) == 0
    assert len(recorded) == 1
    options = recorded[0]
    assert options.no_ai_sync
    assert options.replica_sync
    assert options.vm_setup
    assert options.no_vm_sync


@pytest.mark.parametrize(
    "flag",
    tuple(flag for flag, _attribute in _SWITCHES),
)
def test_post_apply_rejects_a_value_for_a_bare_switch(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    flag: str,
) -> None:
    """A bare switch takes no value, so a supplied value is a usage error."""
    recorded = _options(monkeypatch)
    assert (
        service_entries.post_apply_main(("--repo-root", str(tmp_path), flag, "true"))
        == 2
    )
    assert recorded == []
    assert "unknown argument: true" in capsys.readouterr().err


@pytest.mark.parametrize(
    "flag",
    tuple(flag for flag, _attribute in _SWITCHES),
)
def test_post_apply_rejects_switch_as_a_valued_flag_value(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    flag: str,
) -> None:
    """A bare switch cannot stand in for the value of a valued flag."""
    recorded = _options(monkeypatch)
    assert service_entries.post_apply_main(("--repo-root", flag)) == 2
    assert recorded == []
    assert "--repo-root requires a value" in capsys.readouterr().err


def _repo(tmp_path: Path) -> Path:
    """Return an existing repository root below ``tmp_path``."""
    repo = tmp_path / "repo"
    repo.mkdir()
    return repo


def test_artifacts_main_uses_the_managed_user_root(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The USER root is resolved through managed_paths from LOCALAPPDATA."""
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    captured: list[Path] = []
    monkeypatch.setattr(service_entries.artifacts, "read_lockfile", lambda _root: {})

    def converge(
        user_root: Path, *_args: object, **_kwargs: object
    ) -> tuple[Path, ...]:
        """Record the root the artifacts are deployed under."""
        captured.append(user_root)
        return ()

    monkeypatch.setattr(service_entries.artifacts, "converge", converge)
    assert (
        service_entries.artifacts_main(
            ["--repo-root", str(_repo(tmp_path)), "--enabled", "false"]
        )
        == 0
    )
    assert captured == [tmp_path / "local" / "nucleus"]


def test_safe_delete_main_uses_the_managed_user_root_and_profile(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Both env variables resolve through managed_paths without losing separators."""
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "lad"))
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "profile"))
    monkeypatch.setenv("HOME", str(tmp_path / "other"))
    captured: list[tuple[Path, Path]] = []

    def converge(
        repo_root: Path,
        user_root: Path,
        user_profile: Path,
        *,
        enabled: bool,
    ) -> None:
        """Record the two roots the shims converge under."""
        del repo_root, enabled
        captured.append((user_root, user_profile))

    monkeypatch.setattr(service_entries.safe_delete_shims, "converge", converge)
    assert (
        service_entries.safe_delete_main(
            ["--repo-root", str(_repo(tmp_path)), "--enabled", "true"]
        )
        == 0
    )
    assert captured == [(tmp_path / "lad" / "nucleus", tmp_path / "profile")]


def test_harness_models_main_falls_back_to_the_managed_profile(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An absent --home resolves USERPROFILE rather than the invoking HOME."""
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "profile"))
    monkeypatch.setenv("HOME", str(tmp_path / "other"))
    captured: list[Path] = []

    def converge(
        repo_root: Path,
        host: str,
        home: Path,
        *,
        enabled: bool,
        master_key_file: Path | None,
    ) -> None:
        """Record the home the model slots merge into."""
        del repo_root, host, enabled, master_key_file
        captured.append(home)

    monkeypatch.setattr(service_entries.harness_models, "converge", converge)
    assert (
        service_entries.harness_models_main(
            [
                "--repo-root",
                str(_repo(tmp_path)),
                "--host",
                "Windows",
                "--enabled",
                "true",
            ]
        )
        == 0
    )
    assert captured == [tmp_path / "profile"]


def test_cloud_drives_main_uses_the_managed_user_root(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Logs and the cloud-drive directory hang below the managed USER root."""
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "lad"))
    monkeypatch.setattr(
        service_entries,
        "_user_records",
        lambda _root: ({"homeDirectory": str(tmp_path / "home"), "cloudDrives": {}},),
    )
    monkeypatch.setattr(service_entries, "_rclone_dir", lambda: "/rclone")
    captured: list[tuple[Path, Path]] = []

    def converge(
        home: Path,
        config: object,
        repo_root: Path,
        rclone_dir: Path,
        *,
        logs: Path,
        cloud_drive_dir: Path,
    ) -> None:
        """Record the two directories below the USER root."""
        del home, config, repo_root, rclone_dir
        captured.append((logs, cloud_drive_dir))

    monkeypatch.setattr(service_entries.cloud_drive_catalog, "converge", converge)
    assert (
        service_entries.cloud_drives_main(
            ["--repo-root", str(_repo(tmp_path)), "--enabled", "true"]
        )
        == 0
    )
    expected = tmp_path / "lad" / "nucleus"
    assert captured == [(expected / "logs", expected / "cloud-drive")]


def test_camilladsp_heartbeat_defaults_config_under_the_managed_profile(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The default config hangs below USERPROFILE, not an implied empty path."""
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "profile"))
    monkeypatch.setenv("HOME", str(tmp_path / "other"))
    sentinel = object()
    monkeypatch.setattr(service_entries.scheduled_tasks, "LiveTasks", lambda: sentinel)
    monkeypatch.setattr(service_entries.log_management, "repo_root", lambda: tmp_path)
    monkeypatch.setattr(
        service_entries,
        "_log_root",
        lambda _parsed, *, system=False: tmp_path / "logs",
    )
    captured: list[dict[str, object]] = []

    def heartbeat(**kwargs: object) -> None:
        """Record the heartbeat convergence arguments."""
        captured.append(kwargs)

    monkeypatch.setattr(
        service_entries.user_services, "camilladsp_heartbeat_service", heartbeat
    )
    assert (
        service_entries.camilladsp_heartbeat_main(
            ["--enabled", "true", "--port", "1234"]
        )
        == 0
    )
    assert captured[0]["config_file"] == (
        tmp_path / "profile" / ".config" / "camilladsp" / "configs" / "config.yml"
    )
    assert captured[0]["tasks"] is sentinel


@pytest.mark.parametrize(
    "entry,attribute",
    (
        ("redis_main", "sync_redis_service"),
        ("postgres_main", "sync_postgres_service"),
    ),
)
def test_redis_and_postgres_use_program_data_from_the_environment(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    entry: str,
    attribute: str,
) -> None:
    """The system services resolve ProgramData from PROGRAMDATA."""
    program_data = tmp_path / "ProgramData"
    monkeypatch.setenv("PROGRAMDATA", str(program_data))
    captured: list[Path] = []

    def converge(repo_root: Path, program_data: Path, *, enabled: bool) -> bool:
        """Record ProgramData without touching the service."""
        del repo_root, enabled
        captured.append(program_data)
        return True

    monkeypatch.setattr(service_entries.system_services, attribute, converge)
    assert (
        getattr(service_entries, entry)(
            ["--repo-root", str(_repo(tmp_path)), "--enabled", "true"]
        )
        == 0
    )
    assert captured == [program_data]


def test_caddy_main_uses_program_data_from_the_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Caddy resolves its ProgramData root from the environment."""
    program_data = tmp_path / "ProgramData"
    monkeypatch.setenv("PROGRAMDATA", str(program_data))
    captured: list[Path] = []

    def converge(repo_root: Path, data: Path, *, enabled: bool) -> bool:
        """Record the ProgramData the Caddy step received."""
        del repo_root, enabled
        captured.append(data)
        return True

    monkeypatch.setattr(service_entries.caddy_service, "sync_caddy_service", converge)
    assert (
        service_entries.caddy_main(
            ["--repo-root", str(_repo(tmp_path)), "--enabled", "true"]
        )
        == 0
    )
    assert captured == [program_data]


def test_openssh_main_uses_program_data_from_the_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """OpenSSH posture resolves its ProgramData root from the environment."""
    program_data = tmp_path / "ProgramData"
    monkeypatch.setenv("PROGRAMDATA", str(program_data))
    captured: list[Path] = []

    def openssh(data: Path, *, enabled: bool = True) -> bool:
        """Record the ProgramData the OpenSSH step received."""
        del enabled
        captured.append(data)
        return True

    monkeypatch.setattr(service_entries.system_posture, "openssh_server", openssh)
    assert service_entries.openssh_main(["--enabled", "true"]) == 0
    assert captured == [program_data]


def test_litellm_main_uses_program_data_from_the_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """LiteLLM resolves its ProgramData root from the environment."""
    program_data = tmp_path / "ProgramData"
    monkeypatch.setenv("PROGRAMDATA", str(program_data))
    captured: list[Path] = []

    def converge(
        repo_root: Path,
        data: Path,
        *,
        enabled: bool,
        secrets_dir: Path,
        secrets_file: Path,
        decrypt: object,
    ) -> bool:
        """Record the ProgramData the LiteLLM step received."""
        del repo_root, enabled, secrets_dir, secrets_file, decrypt
        captured.append(data)
        return True

    monkeypatch.setattr(
        service_entries.system_services, "sync_litellm_service", converge
    )
    assert (
        service_entries.litellm_main(
            [
                "--repo-root",
                str(_repo(tmp_path)),
                "--enabled",
                "true",
                "--secrets-dir",
                str(tmp_path / "secrets"),
                "--gpg-exe",
                "gpg",
                "--host-key-path",
                str(tmp_path / "host-key"),
                "--sops-exe",
                "sops",
                "--primary-ssh-key-path",
                "",
            ]
        )
        == 0
    )
    assert captured == [program_data]
