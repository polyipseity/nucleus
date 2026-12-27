"""Tests for the three managed service steps."""

import pathlib
import sys
from collections.abc import Mapping, Sequence

import pytest

from nucleus.core import process, stream
from nucleus_windows import misc, system_services

"""Public API of this module."""
__all__: tuple[str, ...] = ()

"""The service name the gateway is registered under."""
_LITELLM_SERVICE = "nucleus-litellm"

"""The service declaration every test starts from."""
_SERVICES = """\
{
  "redis": {"network": {"default": {"protocol": "tcp", "host": "127.0.0.2", "port": 6380}}},
  "postgres": {"network": {"default": {"protocol": "tcp", "host": "127.0.0.3", "port": 5433}}},
  "litellm": {"network": {"default": {"protocol": "http", "host": "127.0.0.4", "port": 4001}}}
}
"""


@pytest.fixture(name="repo")
def fixture_repo(tmp_path: pathlib.Path) -> pathlib.Path:
    """Return a repository root holding the service declaration."""
    declaration = tmp_path / "repo" / "src" / "nucleus_svc" / "services.json"
    declaration.parent.mkdir(parents=True)
    declaration.write_text(_SERVICES)
    return tmp_path / "repo"


@pytest.fixture(name="services")
def fixture_services(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> list[tuple[str, ...]]:
    """Return the service calls the steps make, intercepted."""
    calls: list[tuple[str, ...]] = []
    monkeypatch.setattr(misc, "service_exists", lambda _n, **kwargs: False)
    monkeypatch.setattr(
        misc,
        "set_nucleus_service",
        lambda n, b, d, x, **kwargs: calls.append((n, b, x)),
    )
    monkeypatch.setattr(
        misc, "remove_nucleus_service", lambda n, **kwargs: calls.append((n,))
    )
    logs = tmp_path / "logs"
    logs.mkdir()
    monkeypatch.setattr(
        system_services.log_management, "system_log_dir", lambda _root: logs
    )
    return calls


@pytest.fixture(name="binaries")
def fixture_binaries(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Return every program the steps resolve, answering one per name."""
    resolved: list[str] = []

    def which(name: str) -> str | None:
        """Answer a plausible install path for every name."""
        resolved.append(name)
        return f"/bin/{name}"

    monkeypatch.setattr(system_services.shutil, "which", which)
    return resolved


def _program_data(tmp_path: pathlib.Path) -> pathlib.Path:
    """Return a ProgramData directory the step can write into."""
    return tmp_path / "ProgramData"


def _registered_image_path(services: list[tuple[str, ...]]) -> str:
    """Return the image path the step registered, which is the second word."""
    recorded = [call for call in services if call[0] == _LITELLM_SERVICE]
    assert recorded, "the LiteLLM service was never registered"
    return recorded[-1][1]


def test_redis_writes_the_acl_and_the_configuration(
    repo: pathlib.Path,
    services: list[tuple[str, ...]],
    binaries: list[str],
    tmp_path: pathlib.Path,
) -> None:
    """Both generated files carry the endpoint and the two ACL users."""
    program_data = _program_data(tmp_path)
    secrets = program_data / "nucleus" / "secrets"
    secrets.mkdir(parents=True)
    (secrets / "env_redis_password").write_text("admin-secret\n")
    (secrets / "env_redis_user_litellm_password").write_text("scoped-secret\n")
    assert system_services.sync_redis_service(repo, program_data, enabled=True) is True
    root = program_data / "nucleus" / "redis"
    assert (root / "users.acl").read_text().splitlines()[2:] == [
        "user default on >admin-secret ~* &* +@all",
        "user litellm on >scoped-secret ~litellm:* &litellm:* +@all -@admin",
    ]
    configuration = (root / "redis.conf").read_text()
    assert "bind 127.0.0.2\n" in configuration
    assert "port 6380\n" in configuration
    assert f"aclfile {root / 'users.acl'}\n" in configuration
    assert f'logfile "{tmp_path / "logs" / "redis" / "redis.log"}"\n' in configuration
    assert services[0][0] == "nucleus-redis"


def test_redis_without_its_secret_is_an_error(
    repo: pathlib.Path,
    services: list[tuple[str, ...]],
    binaries: list[str],
    tmp_path: pathlib.Path,
) -> None:
    """A missing password stops the apply rather than inventing one."""
    program_data = _program_data(tmp_path)
    with pytest.raises(
        ValueError, match="Redis default user password secret not found at"
    ):
        system_services.sync_redis_service(repo, program_data, enabled=True)


def test_redis_without_the_scoped_secret_is_an_error(
    repo: pathlib.Path,
    services: list[tuple[str, ...]],
    binaries: list[str],
    tmp_path: pathlib.Path,
) -> None:
    """Both ACL users are required, so the second is checked too."""
    program_data = _program_data(tmp_path)
    secrets = program_data / "nucleus" / "secrets"
    secrets.mkdir(parents=True)
    (secrets / "env_redis_password").write_text("admin-secret\n")
    with pytest.raises(ValueError, match="Redis LiteLLM ACL secret not found at"):
        system_services.sync_redis_service(repo, program_data, enabled=True)


def test_disabling_removes_only_a_present_service(
    repo: pathlib.Path, services: list[tuple[str, ...]], tmp_path: pathlib.Path
) -> None:
    """An absent service needs no removal, and the step still answers."""
    assert (
        system_services.sync_redis_service(repo, _program_data(tmp_path), enabled=False)
        is False
    )
    assert services == []


def test_disabling_removes_a_present_service(
    repo: pathlib.Path,
    services: list[tuple[str, ...]],
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A present service is removed once."""
    monkeypatch.setattr(misc, "service_exists", lambda _n, **kwargs: True)
    assert (
        system_services.sync_redis_service(repo, _program_data(tmp_path), enabled=False)
        is False
    )
    assert services == [("nucleus-redis",)]


def test_a_missing_repo_root_is_an_error(tmp_path: pathlib.Path) -> None:
    """The step names the root it could not find."""
    with pytest.raises(FileNotFoundError, match="RepoRoot does not exist"):
        system_services.sync_redis_service(tmp_path / "absent", tmp_path, enabled=True)


def test_postgres_initialises_once_and_writes_both_configs(
    repo: pathlib.Path,
    services: list[tuple[str, ...]],
    binaries: list[str],
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The data directory starts empty, so initdb runs and the configs land."""
    program_data = _program_data(tmp_path)
    secrets = program_data / "nucleus" / "secrets"
    secrets.mkdir(parents=True)
    (secrets / "env_postgres_password").write_text("pg-secret\n")
    launched: list[tuple[str, ...]] = []

    def run(argv: tuple[str, ...], **_options: object) -> process.Completed:
        """Record the launch, and create the version file initdb would write."""
        launched.append(tuple(argv))
        if argv[1] == "-D":
            (pathlib.Path(argv[2]) / "PG_VERSION").write_text("18\n")
        return process.Completed(argv=tuple(argv), returncode=0, stdout="", stderr="")

    monkeypatch.setattr(system_services, "_run", run)
    monkeypatch.setattr(
        system_services.stream,
        "run",
        lambda argv, **_options: process.Completed(
            argv=tuple(argv), returncode=0, stdout="", stderr=""
        ),
    )
    assert (
        system_services.sync_postgres_service(repo, program_data, enabled=True) is True
    )
    data = program_data / "nucleus" / "postgres" / "data"
    assert "listen_addresses = '127.0.0.3'\n" in (data / "postgresql.conf").read_text()
    assert "port = 5433\n" in (data / "postgresql.conf").read_text()
    assert (
        "host    all             all             127.0.0.1/32            scram-sha-256\n"
        in (data / "pg_hba.conf").read_text()
    )
    assert launched[0][1:] == (
        "-D",
        str(data),
        *system_services._INITDB,
        "--pwfile=" + str(program_data / "nucleus" / "postgres" / "initdb.pwfile"),
    )
    assert services[0][0] == "nucleus-postgres"


def test_postgres_bootstrap_psql_is_hidden_secret(
    repo: pathlib.Path,
    services: list[tuple[str, ...]],
    binaries: list[str],
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Bootstrap SQL output stays hidden, keeps no password, and leaks nothing."""
    program_data = _program_data(tmp_path)
    secrets = program_data / "nucleus" / "secrets"
    secrets.mkdir(parents=True)
    password = "pg-plaintext-password"
    (secrets / "env_postgres_password").write_text(password + "\n")
    data = program_data / "nucleus" / "postgres" / "data"
    data.mkdir(parents=True)
    (data / "PG_VERSION").write_text("18\n")
    monkeypatch.setattr(system_services.time, "sleep", lambda _s: None)
    monkeypatch.setattr(
        system_services,
        "_run",
        lambda argv, **_o: process.Completed(
            argv=tuple(argv), returncode=0, stdout="", stderr=""
        ),
    )
    real_run = stream.run
    seen: list[
        tuple[tuple[str, ...], stream.Display, str, stream.HiddenReason | None, bool]
    ] = []
    completed: list[process.Completed] = []

    def run(
        argv: Sequence[str],
        *,
        display: stream.Display,
        label: str,
        reason: stream.HiddenReason | None = None,
        check: bool = False,
        report: stream.Report | None = None,
        stage: str = "rebuild",
    ) -> process.Completed:
        """Record the psql options and run a child that echoes the password."""
        seen.append((tuple(argv), display, label, reason, check))
        script = (
            "import sys\n"
            "sys.stdout.reconfigure(newline='\\n')\n"
            "sys.stderr.reconfigure(newline='\\n')\n"
            f"print({password!r}, flush=True)\n"
            f"sys.stderr.write({(password + chr(10))!r})\n"
            "sys.stderr.flush()\n"
            "raise SystemExit(1)\n"
        )
        result = real_run(
            (sys.executable, "-u", "-c", script),
            display=display,
            label=label,
            reason=reason,
            check=check,
        )
        completed.append(result)
        return result

    monkeypatch.setattr(system_services.stream, "run", run)
    with pytest.raises(
        RuntimeError, match="PostgreSQL bootstrap SQL failed with exit code 1"
    ) as caught:
        system_services.sync_postgres_service(repo, program_data, enabled=True)
    assert seen[0][0][0] == "/bin/psql.exe"
    assert seen[0][0][-4:] == (
        "-v",
        "ON_ERROR_STOP=1",
        "-f",
        str(program_data / "nucleus" / "postgres" / "bootstrap.sql"),
    )
    assert seen[0][1] is stream.Display.HIDDEN
    assert seen[0][2] == system_services._LABEL
    assert seen[0][3] is stream.HiddenReason.SECRET
    assert seen[0][4] is False
    assert completed[0].stdout == password + "\n"
    assert completed[0].stderr == password + "\n"
    assert password in completed[0].stdout
    assert password not in str(caught.value)
    captured = capsys.readouterr()
    assert password not in captured.out + captured.err
    assert password not in caplog.text
    assert not (program_data / "nucleus" / "postgres" / "bootstrap.sql").exists()


def test_postgres_skips_initdb_when_the_data_directory_exists(
    repo: pathlib.Path,
    services: list[tuple[str, ...]],
    binaries: list[str],
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An existing cluster is reused, so a second apply never re-initialises it."""
    program_data = _program_data(tmp_path)
    secrets = program_data / "nucleus" / "secrets"
    secrets.mkdir(parents=True)
    (secrets / "env_postgres_password").write_text("pg-secret\n")
    data = program_data / "nucleus" / "postgres" / "data"
    data.mkdir(parents=True)
    (data / "PG_VERSION").write_text("18\n")
    launched: list[tuple[str, ...]] = []
    monkeypatch.setattr(
        system_services,
        "_run",
        lambda argv, **_o: (
            launched.append(tuple(argv)),
            process.Completed(argv=tuple(argv), returncode=0, stdout="", stderr=""),
        )[1],
    )
    monkeypatch.setattr(
        system_services.stream,
        "run",
        lambda argv, **_options: process.Completed(
            argv=tuple(argv), returncode=0, stdout="", stderr=""
        ),
    )
    system_services.sync_postgres_service(repo, program_data, enabled=True)
    assert not any("initdb" in argv[0] for argv in launched)


def test_postgres_removes_the_password_file_after_a_failure(
    repo: pathlib.Path,
    services: list[tuple[str, ...]],
    binaries: list[str],
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A plaintext password must not outlive a failed initialisation."""
    program_data = _program_data(tmp_path)
    secrets = program_data / "nucleus" / "secrets"
    secrets.mkdir(parents=True)
    (secrets / "env_postgres_password").write_text("pg-secret\n")
    monkeypatch.setattr(
        system_services,
        "_run",
        lambda argv, **_o: process.Completed(
            argv=tuple(argv), returncode=1, stdout="", stderr=""
        ),
    )
    with pytest.raises(RuntimeError, match="initdb failed with exit code 1"):
        system_services.sync_postgres_service(repo, program_data, enabled=True)
    assert not (program_data / "nucleus" / "postgres" / "initdb.pwfile").exists()


def test_postgres_without_its_secret_is_an_error(
    repo: pathlib.Path,
    services: list[tuple[str, ...]],
    binaries: list[str],
    tmp_path: pathlib.Path,
) -> None:
    """The message names the catalogue entry and the files that declare it."""
    with pytest.raises(
        ValueError,
        match=(
            "add env_postgres_password to src/nucleus/environment/env-secrets.json "
            "and src/secrets/system.yml"
        ),
    ):
        system_services.sync_postgres_service(
            repo, _program_data(tmp_path), enabled=True
        )


def test_postgres_never_becoming_ready_is_an_error(
    repo: pathlib.Path,
    services: list[tuple[str, ...]],
    binaries: list[str],
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A cluster that never accepts a connection is reported, not assumed."""
    program_data = _program_data(tmp_path)
    secrets = program_data / "nucleus" / "secrets"
    secrets.mkdir(parents=True)
    (secrets / "env_postgres_password").write_text("pg-secret\n")
    data = program_data / "nucleus" / "postgres" / "data"
    data.mkdir(parents=True)
    (data / "PG_VERSION").write_text("18\n")
    monkeypatch.setattr(system_services.time, "sleep", lambda _s: None)
    monkeypatch.setattr(
        system_services,
        "_run",
        lambda argv, **_o: process.Completed(
            argv=tuple(argv), returncode=1, stdout="", stderr=""
        ),
    )
    with pytest.raises(TimeoutError, match="did not become ready on 127.0.0.3:5433"):
        system_services.sync_postgres_service(repo, program_data, enabled=True)


def test_litellm_links_the_configuration_and_writes_the_wrapper(
    repo: pathlib.Path,
    services: list[tuple[str, ...]],
    binaries: list[str],
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The config is a link to the source and the image path runs the entry point."""
    program_data = _program_data(tmp_path)
    configs = repo / "src" / "nucleus_ai" / "configs" / "litellm"
    configs.mkdir(parents=True)
    (configs / "config.yml").write_text("model_list: []\n")
    (configs / "cline_handler.py").write_text("# handler\n")
    catalog = repo / "src" / "nucleus" / "environment" / "env-secrets.json"
    catalog.parent.mkdir(parents=True)
    catalog.write_text(
        '{"secrets": [{"name": "env_openai_api_key", "envVar": "OPENAI_API_KEY",'
        ' "consumers": ["litellm"]}, {"name": "env_other", "envVar": "OTHER",'
        ' "consumers": ["nucleus"]}]}'
    )
    monkeypatch.setattr(
        system_services.small, "set_delete_protection", lambda _c, _p, **kwargs: None
    )
    secrets_dir = repo / "src" / "secrets"
    secrets_dir.mkdir(parents=True)
    (secrets_dir / "system.yml").write_text("encrypted: true\n")
    written = system_services.sync_litellm_service(
        repo,
        program_data,
        enabled=True,
        secrets_dir=secrets_dir,
        secrets_file=catalog,
        decrypt=lambda _path: {"env_openai_api_key": "sk-1", "env_other": "nope"},
    )
    assert written is True
    root = program_data / "nucleus" / "litellm"
    assert (root / "litellm-config.yml").is_symlink()
    assert (root / "litellm-config.yml").resolve() == configs / "config.yml"
    image_path = _registered_image_path(services)
    assert image_path.startswith('pwsh.exe -NoLogo -ExecutionPolicy Bypass -Command ".')
    assert "Invoke-NucleusPythonHandover -Command 'litellm'" in image_path
    assert "'/bin/litellm'" in image_path
    assert '"file": "env_openai_api_key"' in image_path
    assert '"env": "OPENAI_API_KEY"' in image_path
    assert "env_other" not in image_path
    assert not (root / "run-litellm.ps1").exists()
    assert (
        program_data / "nucleus" / "secrets" / "env_openai_api_key"
    ).read_text() == "sk-1"
    # Every `env_` property in the bundle is written; the catalogue only
    # decides which of them the wrapper passes to LiteLLM.
    assert (program_data / "nucleus" / "secrets" / "env_other").read_text() == "nope"


def test_litellm_without_its_binary_reports_and_stops(
    repo: pathlib.Path,
    services: list[tuple[str, ...]],
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A missing binary is said out loud rather than raising mid-apply."""
    monkeypatch.setattr(system_services.shutil, "which", lambda _n: None)
    reported: list[str] = []
    monkeypatch.setattr(
        system_services,
        "_report",
        lambda _c, m, level=None, **kwargs: reported.append(m),
    )
    assert (
        system_services.sync_litellm_service(
            repo,
            _program_data(tmp_path),
            enabled=True,
            secrets_dir=repo / "src" / "secrets",
            secrets_file=repo / "catalog.json",
            decrypt=lambda _path: {},
        )
        is False
    )
    assert reported == [
        "binary not found; ensure Invoke-UvSetup has installed 'litellm[proxy]'"
    ]


def test_the_materialiser_writes_only_changed_env_keys(tmp_path: pathlib.Path) -> None:
    """An unchanged key is not rewritten, so a second apply touches nothing."""
    destination = tmp_path / "secrets"
    destination.mkdir()
    (destination / "env_keep").write_text("same")
    blobs: Mapping[str, object] = {
        "env_keep": "same",
        "env_new": "fresh",
        "ssh_key": "x",
    }
    bundle = tmp_path / "system.yml"
    bundle.write_text("")
    written = system_services._materialise(destination, bundle, lambda _p: blobs)
    assert written == (destination / "env_new",)
    assert not (destination / "ssh_key").exists()


def test_the_materialiser_needs_its_bundle(tmp_path: pathlib.Path) -> None:
    """A missing bundle materialises nothing rather than raising."""
    assert (
        system_services._materialise(
            tmp_path, tmp_path / "absent.yml", lambda _p: {"env_a": "b"}
        )
        == ()
    )
