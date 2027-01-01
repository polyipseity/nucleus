"""Pin the Windows service entry points and their error statuses."""

import json
import sys
from collections.abc import Callable, Sequence
from pathlib import Path

import pytest

from nucleus.core import process, repo, stream
from nucleus.core.command import command_argv
from nucleus_windows import misc, post_apply, service_entries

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


def test_post_apply_fails_the_entry_when_a_step_failed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A failed post-apply step answers non-zero instead of reading as a success."""
    monkeypatch.setattr(post_apply, "post_apply", lambda *_args, **_options: ("gc",))
    assert service_entries.post_apply_main(("--repo-root", str(tmp_path))) == 1


def test_the_verification_step_runs_the_verify_verb(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The verification step asks ``nucleus svc verify`` instead of bare help."""
    seen: list[tuple[str, ...]] = []

    def fake_child(
        argv: tuple[str, ...], *, report: stream.Report | None, stage: str
    ) -> process.Completed:
        """Record the child argv and answer the inactive-service status."""
        del report, stage
        seen.append(argv)
        return process.Completed(argv=argv, returncode=1, stdout="", stderr="")

    monkeypatch.setattr(service_entries, "_run_post_apply_child", fake_child)
    assert service_entries._run_step("svc", tmp_path) is False
    assert seen == [command_argv(tmp_path / "src", "svc", "verify")]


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
        **_kwargs: object,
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

    def converge_live(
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

    monkeypatch.setattr(service_entries.harness_models, "converge_live", converge_live)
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


def test_harness_models_main_merges_the_live_checkout_not_the_snapshot(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A snapshot --repo-root still merges the checkout the resolver answers."""
    live = tmp_path / "live"
    snapshot = tmp_path / "store" / "source"
    live.mkdir()
    snapshot.mkdir(parents=True)
    roots: list[Path] = []

    def converge(
        repo_root: Path,
        host: str,
        home: Path,
        *,
        enabled: bool,
        master_key_file: Path | None,
        run: Callable[[Sequence[str]], int] | None = None,
    ) -> None:
        """Record the root the model slots are merged from."""
        del host, home, enabled, master_key_file, run
        roots.append(repo_root)

    monkeypatch.setattr(repo, "repository_root", lambda: live)
    # WHY the env pin: resolving a non-store hint publishes it, so the pin keeps
    # that write from outliving the test.
    monkeypatch.setenv("NUCLEUS_REPO_ROOT", str(live))
    monkeypatch.setattr(service_entries.harness_models, "converge", converge)

    assert (
        service_entries.harness_models_main(
            [
                "--repo-root",
                str(snapshot),
                "--host",
                "Windows",
                "--home",
                str(tmp_path / "profile"),
                "--enabled",
                "true",
            ]
        )
        == 0
    )
    assert roots == [live]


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
        **_kwargs: object,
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


def test_windows_service_health_requires_explicit_scope_and_clears_only_that_scope(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The internal entry requires --scope and resets only the named store."""
    monkeypatch.setattr(
        service_entries.health_records.context, "user_root", lambda: tmp_path / "user"
    )
    monkeypatch.setattr(
        service_entries.health_records.context,
        "system_root",
        lambda: tmp_path / "system",
    )
    monkeypatch.setattr(
        service_entries.health_records, "boot_id", lambda **_kwargs: "boot-1"
    )
    monkeypatch.setattr(service_entries.privilege, "is_administrator", lambda: True)
    user_store = service_entries.health_records.HealthStore(
        scope="user", root=tmp_path / "user"
    )
    system_store = service_entries.health_records.HealthStore(
        scope="system", root=tmp_path / "system"
    )
    user_store.set_blocked("shared", "crash-loop", "restart-loop")
    system_store.set_blocked("shared", "crash-loop", "restart-loop")

    assert service_entries.service_health_main(()) == 2
    assert "missing required argument: --scope" in capsys.readouterr().err
    assert service_entries.service_health_main(("--scope", "bogus")) == 2
    assert "--scope must be user or system" in capsys.readouterr().err
    assert user_store.is_blocked("shared") is True
    assert system_store.is_blocked("shared") is True

    assert service_entries.service_health_main(("--scope", "user")) == 0
    assert user_store.is_blocked("shared") is False
    assert system_store.is_blocked("shared") is True

    user_store.set_blocked("shared", "crash-loop", "restart-loop")
    assert service_entries.service_health_main(("--scope", "system")) == 0
    assert user_store.is_blocked("shared") is True
    assert system_store.is_blocked("shared") is False


def test_windows_service_health_threads_report_and_stage_to_reset_scope(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The service entry forwards its report and stage into the shared reset."""
    seen: list[tuple[str, stream.Report | None, str]] = []

    def reset(
        scope: str,
        *,
        report: stream.Report | None = None,
        stage: str = "rebuild",
    ) -> None:
        """Record the scope and threaded arguments."""
        seen.append((scope, report, stage))

    monkeypatch.setattr(service_entries.health_records, "reset_scope", reset)
    monkeypatch.setattr(service_entries.privilege, "is_administrator", lambda: True)
    report = stream.Report(frozenset(), tmp_path / "apply.log")

    assert (
        service_entries.service_health_main(
            ("--scope", "user"), report=report, stage="health"
        )
        == 0
    )
    assert seen == [("user", report, "health")]


def test_windows_service_health_instance_read_rejects_contradicting_scope(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """An --instance read refuses a --scope that contradicts the registry row."""
    monkeypatch.setattr(
        service_entries.health_records.context, "user_root", lambda: tmp_path / "user"
    )
    monkeypatch.setattr(
        service_entries.health_records.context,
        "system_root",
        lambda: tmp_path / "system",
    )
    monkeypatch.setattr(
        service_entries.health_records, "boot_id", lambda **_kwargs: "boot-1"
    )
    monkeypatch.setattr(service_entries.privilege, "is_administrator", lambda: True)
    monkeypatch.setattr(
        service_entries.context,
        "services_document",
        lambda: {"shared": {"hostEntry": {"scope": "system"}}},
    )
    system_store = service_entries.health_records.HealthStore(
        scope="system", root=tmp_path / "system"
    )
    system_store.set_blocked("shared", "crash-loop", "restart-loop")

    assert (
        service_entries.service_health_main(
            ("--scope", "system", "--instance", "shared")
        )
        == 0
    )
    assert capsys.readouterr().out.strip() == "OK"
    assert (
        service_entries.service_health_main(("--scope", "user", "--instance", "shared"))
        == 2
    )
    assert (
        "--scope user contradicts the registry row scope 'system' for shared"
        in capsys.readouterr().err
    )
    assert system_store.is_blocked("shared") is True


def test_windows_service_health_refuses_unprivileged_system_mutation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """An unprivileged SYSTEM reset is a concrete elevation error and writes nothing."""
    monkeypatch.setattr(
        service_entries.health_records.context, "user_root", lambda: tmp_path / "user"
    )
    monkeypatch.setattr(
        service_entries.health_records.context,
        "system_root",
        lambda: tmp_path / "system",
    )
    monkeypatch.setattr(
        service_entries.health_records, "boot_id", lambda **_kwargs: "boot-1"
    )
    monkeypatch.setattr(service_entries.privilege, "is_administrator", lambda: False)
    system_store = service_entries.health_records.HealthStore(
        scope="system", root=tmp_path / "system"
    )
    system_store.set_blocked("shared", "crash-loop", "restart-loop")

    assert service_entries.service_health_main(("--scope", "system")) == 1
    assert "requires elevation" in capsys.readouterr().err
    assert system_store.is_blocked("shared") is True


def test_winget_configuration_passes_the_user_root_to_the_dsc_apply(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The DSC apply receives the --user-root value the Windows apply supplies."""
    captured: dict[str, object] = {}

    def apply(config_path: Path, **options: object) -> Path:
        """Record the DSC apply arguments and answer the config path."""
        captured["config_path"] = config_path
        captured.update(options)
        return config_path

    monkeypatch.setattr(service_entries.dsc_apply, "apply_configuration", apply)
    user_root = r"C:\Users\Admin\AppData\Local\nucleus"
    assert (
        service_entries.winget_configuration_main(
            (
                "--config-path",
                str(tmp_path / "task.dsc.yml"),
                "--wallpaper-path",
                "",
                "--existing-wallpaper",
                "",
                "--repo-root",
                r"C:\repo",
                "--user-root",
                user_root,
                "--temp-dir",
                str(tmp_path),
                "--fallback-wallpaper",
                "",
            )
        )
        == 0
    )
    assert captured["config_path"] == tmp_path / "task.dsc.yml"
    assert captured["repo_root"] == r"C:\repo"
    assert captured["user_root"] == user_root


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

    def converge(
        repo_root: Path, program_data: Path, *, enabled: bool, **_kwargs: object
    ) -> bool:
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

    def converge(
        repo_root: Path, data: Path, *, enabled: bool, **_kwargs: object
    ) -> bool:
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

    def openssh(data: Path, *, enabled: bool = True, **_kwargs: object) -> bool:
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
        **_kwargs: object,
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


def test_jellyfin_password_reset_uses_the_program_data_jellyfin_root(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The Windows reset reads pins below ProgramData Jellyfin."""
    program_data = tmp_path / "ProgramData"
    monkeypatch.setenv("PROGRAMDATA", str(program_data))
    reset = service_entries.jellyfin_password_reset()
    assert reset.roots == (program_data / "Jellyfin",)


def test_the_windows_jellyfin_pin_reader_rejects_a_path_outside_the_root(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A pin path outside ProgramData Jellyfin never reaches the filesystem."""
    program_data = tmp_path / "ProgramData"
    monkeypatch.setenv("PROGRAMDATA", str(program_data))
    reset = service_entries.jellyfin_password_reset()
    with pytest.raises(ValueError, match="outside the Jellyfin data directory"):
        reset.reader(tmp_path / "outside.json")


def test_the_windows_jellyfin_pin_reader_reads_a_pin_document(
    tmp_path: Path,
) -> None:
    """A readable pin file below the root returns its JSON object."""
    root = tmp_path / "ProgramData" / "Jellyfin"
    pin_file = root / "Server" / "data" / "passwordreset.POLY.json"
    pin_file.parent.mkdir(parents=True)
    document = {
        "Pin": "A1-B2-C3-D4",
        "UserName": "poly",
        "ExpirationDate": "2099-01-01T00:00:00Z",
    }
    pin_file.write_text(json.dumps(document), encoding="utf-8")
    reader = service_entries.jellyfin_pin_reader(root)
    assert reader(pin_file) == document


def _f1_error(capsys: pytest.CaptureFixture[str]) -> str:
    """Return the captured stderr after asserting one F1 error line."""
    err = capsys.readouterr().err
    assert err.startswith("system services: error: ")
    return err


def test_safe_delete_main_reports_missing_local_app_data(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A missing LOCALAPPDATA is one F1 runtime error, never a traceback."""
    monkeypatch.delenv("LOCALAPPDATA", raising=False)
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "profile"))
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    assert (
        service_entries.safe_delete_main(
            ["--repo-root", str(_repo(tmp_path)), "--enabled", "false"]
        )
        == 1
    )
    assert "LOCALAPPDATA" in _f1_error(capsys)


def test_safe_delete_main_reports_missing_profile(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A missing profile variable is one F1 runtime error, never a traceback."""
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "lad"))
    monkeypatch.delenv("USERPROFILE", raising=False)
    monkeypatch.delenv("HOME", raising=False)
    assert (
        service_entries.safe_delete_main(
            ["--repo-root", str(_repo(tmp_path)), "--enabled", "false"]
        )
        == 1
    )
    assert "neither USERPROFILE nor HOME" in _f1_error(capsys)


def test_safe_delete_main_reports_a_failing_callback(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A failing convergence is one F1 runtime error, never a traceback."""
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "lad"))
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "profile"))

    def fail(*_args: object, **_kwargs: object) -> None:
        """Raise the failure the entry point must report."""
        raise OSError("shims failed")

    monkeypatch.setattr(service_entries.safe_delete_shims, "converge", fail)
    assert (
        service_entries.safe_delete_main(
            ["--repo-root", str(_repo(tmp_path)), "--enabled", "false"]
        )
        == 1
    )
    assert "shims failed" in _f1_error(capsys)


def test_artifacts_main_reports_missing_local_app_data(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A missing LOCALAPPDATA is one F1 runtime error, never a traceback."""
    monkeypatch.delenv("LOCALAPPDATA", raising=False)
    monkeypatch.setattr(service_entries.artifacts, "read_lockfile", lambda _root: {})
    assert (
        service_entries.artifacts_main(
            ["--repo-root", str(_repo(tmp_path)), "--enabled", "false"]
        )
        == 1
    )
    assert "LOCALAPPDATA" in _f1_error(capsys)


def test_artifacts_main_reports_a_missing_lockfile(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A lockfile failure is one F1 runtime error, never a traceback."""
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "lad"))
    assert (
        service_entries.artifacts_main(
            ["--repo-root", str(_repo(tmp_path)), "--enabled", "false"]
        )
        == 1
    )
    assert "lockfile not found" in _f1_error(capsys)


def test_artifacts_main_reports_a_failing_callback(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A failing convergence is one F1 runtime error, never a traceback."""
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "lad"))
    monkeypatch.setattr(service_entries.artifacts, "read_lockfile", lambda _root: {})

    def fail(*_args: object, **_kwargs: object) -> tuple[Path, ...]:
        """Raise the failure the entry point must report."""
        raise service_entries.artifacts.ArtifactError("artifacts failed")

    monkeypatch.setattr(service_entries.artifacts, "converge", fail)
    assert (
        service_entries.artifacts_main(
            ["--repo-root", str(_repo(tmp_path)), "--enabled", "false"]
        )
        == 1
    )
    assert "artifacts failed" in _f1_error(capsys)


def test_cloud_drives_main_reports_missing_local_app_data(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A missing LOCALAPPDATA is one F1 runtime error, never a traceback."""
    monkeypatch.delenv("LOCALAPPDATA", raising=False)
    assert (
        service_entries.cloud_drives_main(
            ["--repo-root", str(_repo(tmp_path)), "--enabled", "false"]
        )
        == 1
    )
    assert "LOCALAPPDATA" in _f1_error(capsys)


def test_cloud_drives_main_reports_a_failing_callback(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A failing convergence is one F1 runtime error, never a traceback."""
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "lad"))
    monkeypatch.setattr(
        service_entries,
        "_user_records",
        lambda _root: ({"homeDirectory": str(tmp_path / "home"), "cloudDrives": {}},),
    )
    monkeypatch.setattr(service_entries, "_rclone_dir", lambda: "/rclone")

    def fail(*_args: object, **_kwargs: object) -> None:
        """Raise the failure the entry point must report."""
        raise service_entries.cloud_drive_catalog.CloudDriveError("cloud failed")

    monkeypatch.setattr(service_entries.cloud_drive_catalog, "converge", fail)
    assert (
        service_entries.cloud_drives_main(
            ["--repo-root", str(_repo(tmp_path)), "--enabled", "true"]
        )
        == 1
    )
    assert "cloud failed" in _f1_error(capsys)


def test_replica_task_main_reports_a_failing_callback(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A failing task removal is one F1 runtime error, never a traceback."""

    def fail(_repo_root: Path, *, enabled: bool, **_kwargs: object) -> bool:
        """Raise the scheduler failure the entry point must report."""
        del enabled
        raise service_entries.scheduled_tasks.ScheduledTaskError(5, "denied")

    monkeypatch.setattr(
        service_entries.system_misc, "replica_sync_scheduled_task", fail
    )
    assert (
        service_entries.replica_task_main(
            ["--repo-root", str(_repo(tmp_path)), "--enabled", "false"]
        )
        == 1
    )
    assert "denied" in _f1_error(capsys)


def test_steamcmd_main_reports_a_malformed_user_pair(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A malformed --user pair is one F1 usage error, never a traceback."""
    called: list[object] = []
    monkeypatch.setattr(
        service_entries.steamcmd,
        "provision_steamcmd",
        lambda *args, **kwargs: called.append((args, kwargs)),
    )
    assert (
        service_entries.steamcmd_main(
            [
                "--enabled",
                "true",
                "--repo-root",
                str(_repo(tmp_path)),
                "--host-key",
                "Windows",
                "--download",
                str(tmp_path / "steamcmd.zip"),
                "--user",
                "missing-equals",
            ]
        )
        == 2
    )
    assert called == []
    err = _f1_error(capsys)
    assert "steamcmd" in err
    assert "--user expects name=home" in err


def test_steamcmd_main_reports_a_failing_callback(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A failing provisioner is one F1 runtime error, never a traceback."""

    def fail(*_args: object, **_kwargs: object) -> tuple[Path, ...]:
        """Raise the failure the entry point must report."""
        raise OSError("download failed")

    monkeypatch.setattr(service_entries.steamcmd, "provision_steamcmd", fail)
    assert (
        service_entries.steamcmd_main(
            [
                "--enabled",
                "true",
                "--repo-root",
                str(_repo(tmp_path)),
                "--host-key",
                "Windows",
                "--download",
                str(tmp_path / "steamcmd.zip"),
                "--user",
                f"poly={tmp_path / 'home'}",
            ]
        )
        == 1
    )
    assert "download failed" in _f1_error(capsys)


def test_ssh_host_key_main_reports_a_malformed_timeout(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A non-numeric timeout is one F1 usage error, never a traceback."""
    called: list[object] = []
    monkeypatch.setattr(
        service_entries.system_keys,
        "initialize_ssh_host_key",
        lambda *args, **kwargs: called.append((args, kwargs)),
    )
    assert (
        service_entries.ssh_host_key_main(
            ["--key-path", "key", "--timeout-seconds", "soon"]
        )
        == 2
    )
    assert called == []
    err = _f1_error(capsys)
    assert "ssh-host-key" in err
    assert "--timeout-seconds" in err


def test_ssh_host_key_main_reports_a_failing_callback(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A failing initializer is one F1 runtime error, never a traceback."""

    def fail(*_args: object, **_kwargs: object) -> bool:
        """Raise the failure the entry point must report."""
        raise OSError("sshd failed")

    monkeypatch.setattr(service_entries.system_keys, "initialize_ssh_host_key", fail)
    assert (
        service_entries.ssh_host_key_main(
            ["--key-path", "key", "--timeout-seconds", "5"]
        )
        == 1
    )
    assert "sshd failed" in _f1_error(capsys)


def test_camilladsp_service_main_reports_a_malformed_port(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A non-numeric port is one F1 usage error, never a traceback."""
    called: list[object] = []
    monkeypatch.setattr(service_entries.scheduled_tasks, "LiveTasks", object)
    monkeypatch.setattr(
        service_entries.user_services,
        "camilladsp_service",
        lambda **kwargs: called.append(kwargs),
    )
    monkeypatch.setattr(service_entries.log_management, "repo_root", lambda: tmp_path)
    assert (
        service_entries.camilladsp_service_main(
            [
                "--enabled",
                "true",
                "--home",
                str(tmp_path / "home"),
                "--port",
                "not-a-port",
                "--log-root",
                str(tmp_path / "logs"),
                "--state-dir",
                str(tmp_path / "state"),
            ]
        )
        == 2
    )
    assert called == []
    err = _f1_error(capsys)
    assert "camilladsp-service" in err
    assert "--port" in err


def test_camilladsp_service_main_reports_a_failing_callback(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A failing service registration is one F1 runtime error."""

    def fail(**_kwargs: object) -> None:
        """Raise the failure the entry point must report."""
        raise service_entries.scheduled_tasks.ScheduledTaskError(7, "denied")

    monkeypatch.setattr(service_entries.scheduled_tasks, "LiveTasks", object)
    monkeypatch.setattr(service_entries.user_services, "camilladsp_service", fail)
    monkeypatch.setattr(service_entries.log_management, "repo_root", lambda: tmp_path)
    assert (
        service_entries.camilladsp_service_main(
            [
                "--enabled",
                "true",
                "--home",
                str(tmp_path / "home"),
                "--port",
                "1234",
                "--log-root",
                str(tmp_path / "logs"),
                "--state-dir",
                str(tmp_path / "state"),
            ]
        )
        == 1
    )
    assert "denied" in _f1_error(capsys)


def test_camilladsp_gui_main_reports_a_failing_callback(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A failing GUI registration is one F1 runtime error."""

    def fail(**_kwargs: object) -> None:
        """Raise the failure the entry point must report."""
        raise OSError("gui task failed")

    monkeypatch.setattr(service_entries.scheduled_tasks, "LiveTasks", object)
    monkeypatch.setattr(service_entries.user_services, "camilladsp_gui_service", fail)
    assert (
        service_entries.camilladsp_gui_main(
            ["--enabled", "true", "--home", str(tmp_path / "home")]
        )
        == 1
    )
    assert "gui task failed" in _f1_error(capsys)


def test_camilladsp_heartbeat_uses_the_named_config_without_a_profile(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A named ``--config-file`` needs no profile variables at all."""
    monkeypatch.delenv("USERPROFILE", raising=False)
    monkeypatch.delenv("HOME", raising=False)
    monkeypatch.setattr(service_entries.scheduled_tasks, "LiveTasks", object)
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
            ["--enabled", "true", "--port", "1234", "--config-file", "/cfg.yml"]
        )
        == 0
    )
    assert captured[0]["config_file"] == Path("/cfg.yml")


def test_camilladsp_heartbeat_main_reports_a_malformed_port(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A non-numeric port is one F1 usage error, never a traceback."""
    called: list[object] = []
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "profile"))
    monkeypatch.setattr(service_entries.scheduled_tasks, "LiveTasks", object)
    monkeypatch.setattr(
        service_entries.user_services,
        "camilladsp_heartbeat_service",
        lambda **kwargs: called.append(kwargs),
    )
    monkeypatch.setattr(service_entries.log_management, "repo_root", lambda: tmp_path)
    monkeypatch.setattr(
        service_entries,
        "_log_root",
        lambda _parsed, *, system=False: tmp_path / "logs",
    )
    assert (
        service_entries.camilladsp_heartbeat_main(
            ["--enabled", "true", "--port", "not-a-port"]
        )
        == 2
    )
    assert called == []
    err = _f1_error(capsys)
    assert "camilladsp-heartbeat" in err
    assert "--port" in err


def test_camilladsp_heartbeat_main_reports_missing_profile(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A missing profile variable is one F1 runtime error, never a traceback."""
    called: list[object] = []
    monkeypatch.delenv("USERPROFILE", raising=False)
    monkeypatch.delenv("HOME", raising=False)
    monkeypatch.setattr(service_entries.scheduled_tasks, "LiveTasks", object)
    monkeypatch.setattr(
        service_entries.user_services,
        "camilladsp_heartbeat_service",
        lambda **kwargs: called.append(kwargs),
    )
    monkeypatch.setattr(service_entries.log_management, "repo_root", lambda: tmp_path)
    assert (
        service_entries.camilladsp_heartbeat_main(
            ["--enabled", "true", "--port", "1234"]
        )
        == 1
    )
    assert called == []
    assert "neither USERPROFILE nor HOME" in _f1_error(capsys)


def test_camilladsp_heartbeat_main_reports_a_failing_callback(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A failing heartbeat registration is one F1 runtime error."""

    def fail(**_kwargs: object) -> None:
        """Raise the failure the entry point must report."""
        raise OSError("heartbeat task failed")

    monkeypatch.setenv("USERPROFILE", str(tmp_path / "profile"))
    monkeypatch.setattr(service_entries.scheduled_tasks, "LiveTasks", object)
    monkeypatch.setattr(
        service_entries.user_services, "camilladsp_heartbeat_service", fail
    )
    monkeypatch.setattr(service_entries.log_management, "repo_root", lambda: tmp_path)
    monkeypatch.setattr(
        service_entries,
        "_log_root",
        lambda _parsed, *, system=False: tmp_path / "logs",
    )
    assert (
        service_entries.camilladsp_heartbeat_main(
            ["--enabled", "true", "--port", "1234"]
        )
        == 1
    )
    assert "heartbeat task failed" in _f1_error(capsys)


def test_discord_music_rpc_main_reports_missing_local_app_data(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A missing LOCALAPPDATA is one F1 runtime error, never a relative path."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("LOCALAPPDATA", raising=False)
    monkeypatch.setattr(service_entries.log_management, "repo_root", lambda: tmp_path)
    assert (
        service_entries.discord_music_rpc_main(
            ["--enabled", "true", "--user", "test-user"]
        )
        == 1
    )
    assert "LOCALAPPDATA" in _f1_error(capsys)


def test_discord_music_rpc_main_reports_a_failing_callback(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A failing config link is one F1 runtime error, never a traceback."""
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "lad"))

    def fail(user: str) -> None:
        """Raise the failure the entry point must report."""
        del user
        raise service_entries.config_deploy.ConfigDeployError("link failed")

    monkeypatch.setattr(service_entries, "_discord_config_link", fail)
    assert (
        service_entries.discord_music_rpc_main(
            ["--enabled", "true", "--user", "test-user"]
        )
        == 1
    )
    assert "link failed" in _f1_error(capsys)


def _discord_repo(tmp_path: Path, *users: str) -> Path:
    """Write one discord-music-rpc config overlay for each named user."""
    repo = tmp_path / "repo"
    for user in users:
        source = repo / "src" / "users" / user / "discord-music-rpc" / "config.yml"
        source.parent.mkdir(parents=True, exist_ok=True)
        source.write_text(f"user: {user}\n", encoding="utf-8")
    return repo


def test_discord_music_rpc_main_threads_the_converged_user(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The entry point hands the converged user to the config link."""
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "lad"))
    seen: list[str] = []

    def link(user: str) -> None:
        """Record the user the config link received."""
        seen.append(user)

    monkeypatch.setattr(service_entries, "_discord_config_link", link)
    monkeypatch.setattr(service_entries, "_on_path", lambda _program: True)
    assert (
        service_entries.discord_music_rpc_main(["--enabled", "true", "--user", "guest"])
        == 0
    )
    assert seen == ["guest"]


def test_discord_config_link_resolves_the_source_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The config link resolves the overlay source exactly once."""
    repo = _discord_repo(tmp_path, "default")
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    monkeypatch.setattr(service_entries.log_management, "repo_root", lambda: repo)
    overlay_original = service_entries.user_overlay.resolve_user_config_file
    deploy_original = service_entries.config_deploy.resolve_user_config_file
    calls: list[str] = []

    def overlay_spy(
        user: str, config_name: str, relative_path: str, repo_root: Path
    ) -> Path:
        """Count a resolution made through ``user_overlay``."""
        calls.append("user_overlay")
        return overlay_original(user, config_name, relative_path, repo_root)

    def deploy_spy(
        user: str, config_name: str, relative_path: str, repo_root: Path
    ) -> Path:
        """Count a resolution made through ``config_deploy``."""
        calls.append("config_deploy")
        return deploy_original(user, config_name, relative_path, repo_root)

    monkeypatch.setattr(
        service_entries.user_overlay, "resolve_user_config_file", overlay_spy
    )
    monkeypatch.setattr(
        service_entries.config_deploy, "resolve_user_config_file", deploy_spy
    )
    service_entries._discord_config_link("test-user")
    target = tmp_path / "local" / "discord-music-rpc" / "config.yaml"
    source = repo / "src" / "users" / "default" / "discord-music-rpc" / "config.yml"
    assert len(calls) == 1
    assert target.is_symlink()
    assert target.resolve() == source.resolve()


def test_discord_config_link_prefers_the_per_user_overlay(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A per-user overlay wins over the default one, like the POSIX side."""
    repo = _discord_repo(tmp_path, "default", "test-user")
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    monkeypatch.setattr(service_entries.log_management, "repo_root", lambda: repo)
    service_entries._discord_config_link("test-user")
    target = tmp_path / "local" / "discord-music-rpc" / "config.yaml"
    source = repo / "src" / "users" / "test-user" / "discord-music-rpc" / "config.yml"
    assert target.is_symlink()
    assert target.resolve() == source.resolve()


def test_discord_config_link_keeps_the_default_overlay_without_a_user_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A user with no overlay keeps linking the default config file."""
    repo = _discord_repo(tmp_path, "default")
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    monkeypatch.setattr(service_entries.log_management, "repo_root", lambda: repo)
    service_entries._discord_config_link("test-user")
    target = tmp_path / "local" / "discord-music-rpc" / "config.yaml"
    source = repo / "src" / "users" / "default" / "discord-music-rpc" / "config.yml"
    assert target.is_symlink()
    assert target.resolve() == source.resolve()


def test_rv_packages_entry_threads_report_and_stage_to_the_core_step(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A Windows service entry rejects an unusable root and threads report and stage."""
    seen: list[tuple[Path, stream.Report | None, str]] = []
    report = stream.Report(frozenset(), tmp_path / "apply.log")

    def fake(
        repo_root: Path,
        *,
        enabled: bool,
        rv_exe: str,
        run: object = None,
        report: stream.Report | None = None,
        stage: str = "",
    ) -> None:
        """Record the declared root and threaded options without touching rv."""
        del enabled, rv_exe, run
        seen.append((repo_root, report, stage))

    monkeypatch.setattr(service_entries.rv_packages, "rv_packages_live", fake)
    assert (
        service_entries.rv_packages_main(
            ("--repo-root", str(tmp_path / "absent"), "--enabled", "false"),
            report=report,
            stage="post-apply",
        )
        == 2
    )
    assert seen == []
    status = service_entries.rv_packages_main(
        ("--repo-root", str(tmp_path), "--enabled", "false"),
        report=report,
        stage="post-apply",
    )
    assert status == 0
    assert seen == [(tmp_path, report, "post-apply")]


def test_post_apply_child_uses_report_and_stage_for_hidden_and_shown_stages(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A post-apply step runs through stream.run with the caller's report and stage."""
    root = tmp_path / "repo"
    root.mkdir()
    captured: dict[str, object] = {}

    def fake_post_apply(
        repo_root: Path,
        *,
        options: post_apply.Options,
        run: object,
        available: object,
        gc: object,
    ) -> tuple[str, ...]:
        """Capture and call the threaded step and collector callbacks."""
        del options, available
        captured["run"] = run
        captured["gc"] = gc
        assert callable(run) and callable(gc)
        captured["step"] = run("vm-sync", repo_root)
        captured["gc_status"] = gc(repo_root)
        return ()

    monkeypatch.setattr(post_apply, "post_apply", fake_post_apply)
    monkeypatch.setattr(
        service_entries,
        "command_argv",
        lambda _src, *_args: (
            sys.executable,
            "-c",
            "import sys; sys.stdout.write('gc: 2 paths collected\\n')",
        ),
    )
    log = tmp_path / "apply.log"
    hidden = stream.Report(frozenset(), log)
    assert (
        service_entries.post_apply_main(
            ("--repo-root", str(root)), report=hidden, stage="post-apply"
        )
        == 0
    )
    captured_out = capsys.readouterr()
    assert captured["step"] is True
    assert captured["gc_status"] == 0
    assert "gc: 2 paths collected" not in captured_out.out
    assert "running" not in captured_out.out + captured_out.err
    hidden_log = log.read_text(encoding="utf-8")
    assert hidden_log.count("gc: 2 paths collected") == 2
    assert "post-apply: gc:" not in hidden_log

    shown_log = tmp_path / "shown.log"
    shown = stream.Report(frozenset({"post-apply"}), shown_log)
    assert (
        service_entries.post_apply_main(
            ("--repo-root", str(root)), report=shown, stage="post-apply"
        )
        == 0
    )
    captured_out = capsys.readouterr()
    assert captured_out.out.count("gc: 2 paths collected") == 2
    assert "post-apply: gc:" not in captured_out.out
    assert "running" not in captured_out.out + captured_out.err
    assert sys.executable not in captured_out.out + captured_out.err
    assert shown_log.read_text(encoding="utf-8") == ""


def test_misc_hub_entry_threads_report_and_stage(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The hub entry forwards the caller's report and stage to ``create_hub``."""
    seen: list[tuple[Path, bool, stream.Report | None, str]] = []

    def fake(
        home: Path,
        *,
        dry_run: bool = False,
        report: stream.Report | None = None,
        stage: str = "rebuild",
    ) -> None:
        """Record the hub request without creating junctions."""
        seen.append((home, dry_run, report, stage))

    monkeypatch.setattr(misc, "create_hub", fake)
    report = stream.Report(frozenset(), tmp_path / "apply.log")
    assert (
        service_entries.misc_main(
            ("--name", "hub", "--user-home", str(tmp_path)),
            report=report,
            stage="post-apply",
        )
        == 0
    )
    assert seen == [(tmp_path, False, report, "post-apply")]


def test_misc_hub_entry_reports_a_junction_failure_without_a_traceback(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A failed junction child returns 1 with the error line and no traceback."""
    user_parent = tmp_path / "local"
    user_parent.mkdir()
    system_parent = tmp_path / "programdata"
    system_parent.mkdir()
    for parent in (user_parent, system_parent):
        (parent / "nucleus").mkdir()
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setattr(misc.sys, "platform", "win32")
    monkeypatch.setenv("LOCALAPPDATA", str(user_parent))
    monkeypatch.setenv("ProgramData", str(system_parent))

    def run(argv: Sequence[str], **_options: object) -> process.Completed:
        """Fail the junction PowerShell child the way ``stream.run`` does."""
        raise process.CommandFailed(
            process.Completed(
                argv=tuple(argv), returncode=5, stdout="", stderr="Access denied"
            )
        )

    monkeypatch.setattr(stream, "run", run)
    assert service_entries.misc_main(("--name", "hub", "--user-home", str(home))) == 1
    captured = capsys.readouterr()
    assert "nucleus hub: failed to create junction" in captured.err
    assert "Traceback" not in captured.err


def test_service_entries_uses_the_shared_privilege_probe() -> None:
    """The local elevation helper is gone in favour of nucleus_windows.privilege."""
    assert not hasattr(service_entries, "_is_elevated")
    assert not hasattr(service_entries, "_Shell32")
