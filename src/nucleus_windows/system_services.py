"""Converge the database and the AI gateway as native Windows services.

Redis is the coordination and cache store, PostgreSQL the durable one, LiteLLM
the gateway that reads both. Each is installed through WinGet when its binary is
absent, each keeps its generated configuration under ``ProgramData``, and each
hard-fails on a missing secret rather than inventing a default.

The commands are ``sc.exe`` invocations, so the commands themselves are only
exercised on Windows; everything that decides what to run is exercised here.
"""

import shutil
import sys
import time
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import cast

from nucleus.core import jsonio, output, process, stream
from nucleus.core.output import Level
from nucleus_svc import log_management
from nucleus_windows import misc, script_entries, small

"""Public API of this module."""
__all__ = ("sync_litellm_service", "sync_postgres_service", "sync_redis_service")

"""The label every service child line carries."""
_LABEL = "system-services"

"""The service name Redis is registered under."""
_REDIS_SERVICE = "nucleus-redis"

"""The service name PostgreSQL is registered under."""
_POSTGRES_SERVICE = "nucleus-postgres"

"""The service name LiteLLM is registered under."""
_LITELLM_SERVICE = "nucleus-litellm"

"""The WinGet package that provides the Redis server."""
_REDIS_PACKAGE = "tporadowski.redis"

"""The WinGet package that provides PostgreSQL."""
_POSTGRES_PACKAGE = "PostgreSQL.PostgreSQL.18"

"""The PostgreSQL programs the service needs, in the order they are resolved."""
_POSTGRES_PROGRAMS = ("postgres.exe", "initdb.exe", "psql.exe", "pg_isready.exe")

"""The options ``initdb`` runs with, which the data directory's shape depends on."""
_INITDB = (
    "--username=postgres",
    "--auth-local=trust",
    "--auth-host=scram-sha-256",
    "--encoding=UTF8",
    "--locale=C",
    "--no-instructions",
)


def sync_redis_service(
    repo_root: Path,
    program_data: Path,
    *,
    enabled: bool,
    report: stream.Report | None = None,
    stage: str = "rebuild",
) -> bool:
    """Converge the Redis service, answering whether it should exist."""
    if not repo_root.is_dir():
        raise FileNotFoundError(f"RepoRoot does not exist: {repo_root}")
    if not enabled:
        if misc.service_exists(_REDIS_SERVICE, report=report, stage=stage):
            misc.remove_nucleus_service(_REDIS_SERVICE, report=report, stage=stage)
            _report("redis", f"removed SCM service '{_REDIS_SERVICE}' (disabled)")
        return False
    binary = _binary("redis-server", program_data.parent / "Program Files")
    if binary is None:
        _report(
            "redis", f"redis-server not found; installing via WinGet ({_REDIS_PACKAGE})"
        )
        _install(_REDIS_PACKAGE, report=report, stage=stage)
        binary = _binary("redis-server", program_data.parent / "Program Files")
        if binary is None:
            raise FileNotFoundError(
                "redis-server still not found after WinGet install; check the install log."
            )
    host, port = _endpoint(repo_root, "redis", "127.0.0.1", 6379)
    root = program_data / "nucleus" / "redis"
    root.mkdir(parents=True, exist_ok=True)
    logs = log_management.system_log_dir(repo_root) / "redis"
    logs.mkdir(parents=True, exist_ok=True)
    secrets_dir = program_data / "nucleus" / "secrets"
    admin = _secret(
        secrets_dir / "env_redis_password",
        "Redis default user password secret not found at "
        f"{secrets_dir / 'env_redis_password'}; ensure nucleus apply has materialised "
        "system.yml secrets.",
    )
    scoped = _secret(
        secrets_dir / "env_redis_user_litellm_password",
        "Redis LiteLLM ACL secret not found at "
        f"{secrets_dir / 'env_redis_user_litellm_password'}; ensure nucleus apply has "
        "materialised system.yml secrets.",
    )
    acl = root / "users.acl"
    acl.write_text(
        "# Managed by nucleus vm/service sync. Do not edit by hand.\n"
        "# Generated from SOPS secrets at service-start time.\n"
        f"user default on >{admin} ~* &* +@all\n"
        f"user litellm on >{scoped} ~litellm:* &litellm:* +@all -@admin\n"
    )
    # WHY: a config file rather than arguments, so the ACL path and the log path
    # need no nested quoting inside the SCM command line.
    configuration = root / "redis.conf"
    configuration.write_text(
        "# Managed by nucleus vm/service sync. Do not edit by hand.\n"
        f"bind {host}\n"
        f"port {port}\n"
        f"aclfile {acl}\n"
        "maxmemory-policy volatile-lru\n"
        "save ''\n"
        "appendonly no\n"
        f'logfile "{logs / "redis.log"}"\n'
    )
    existed = misc.service_exists(_REDIS_SERVICE, report=report, stage=stage)
    misc.set_nucleus_service(
        _REDIS_SERVICE,
        f'"{binary}" "{configuration}"',
        "nucleus Redis in-memory data store",
        "Managed Redis for LiteLLM coordination and response cache "
        f"(http://{host}:{port})",
        report=report,
        stage=stage,
    )
    _report(
        "redis", f"{'updated' if existed else 'created'} SCM service '{_REDIS_SERVICE}'"
    )
    _report("redis", f"ensured SCM service on {host}:{port}")
    return True


def sync_postgres_service(
    repo_root: Path,
    program_data: Path,
    *,
    enabled: bool,
    report: stream.Report | None = None,
    stage: str = "rebuild",
) -> bool:
    """Converge the PostgreSQL service and its role, answering whether it should exist."""
    if not repo_root.is_dir():
        raise FileNotFoundError(f"RepoRoot does not exist: {repo_root}")
    if not enabled:
        if misc.service_exists(_POSTGRES_SERVICE, report=report, stage=stage):
            misc.remove_nucleus_service(_POSTGRES_SERVICE, report=report, stage=stage)
            _report("postgres", f"removed SCM service '{_POSTGRES_SERVICE}' (disabled)")
        return False
    programs = _postgres_programs(program_data.parent / "Program Files")
    if programs is None:
        _report(
            "postgres",
            f"postgres binaries not found; installing via WinGet ({_POSTGRES_PACKAGE})",
        )
        _install(_POSTGRES_PACKAGE, report=report, stage=stage)
        programs = _postgres_programs(program_data.parent / "Program Files")
        if programs is None:
            raise FileNotFoundError(
                "PostgreSQL binaries still not found after WinGet install; check "
                "the install log."
            )
    host, port = _endpoint(repo_root, "postgres", "127.0.0.1", 5432)
    root = program_data / "nucleus" / "postgres"
    data = root / "data"
    data.mkdir(parents=True, exist_ok=True)
    logs = log_management.system_log_dir(repo_root) / "postgres"
    logs.mkdir(parents=True, exist_ok=True)
    password_file = program_data / "nucleus" / "secrets" / "env_postgres_password"
    password = _secret(
        password_file,
        f"PostgreSQL password secret not found at {password_file}; add "
        "env_postgres_password to src/nucleus/environment/env-secrets.json and "
        "src/secrets/system.yml, and apply must materialise it before this service "
        "can converge.",
    )
    if not (data / "PG_VERSION").is_file():
        _initialise(
            programs["initdb.exe"],
            data,
            root / "initdb.pwfile",
            password,
            report=report,
            stage=stage,
        )
    (data / "postgresql.conf").write_text(
        "# Managed by nucleus vm/service sync. Do not edit by hand.\n"
        f"listen_addresses = '{host}'\n"
        f"port = {port}\n"
        "password_encryption = 'scram-sha-256'\n"
        "logging_collector = on\n"
        f"log_directory = '{logs.as_posix()}'\n"
        "log_filename = 'postgresql.log'\n"
    )
    (data / "pg_hba.conf").write_text(
        "# Managed by nucleus vm/service sync. Do not edit by hand.\n"
        "local   all             all                                     trust\n"
        "host    all             all             127.0.0.1/32            scram-sha-256\n"
        "host    all             all             ::1/128                 scram-sha-256\n"
    )
    existed = misc.service_exists(_POSTGRES_SERVICE, report=report, stage=stage)
    misc.set_nucleus_service(
        _POSTGRES_SERVICE,
        f'"{programs["postgres.exe"]}" -D "{data}"',
        "nucleus PostgreSQL database",
        f"Managed PostgreSQL for cross-service persistence ({host}:{port})",
        report=report,
        stage=stage,
    )
    _report(
        "postgres",
        f"{'updated' if existed else 'created'} SCM service '{_POSTGRES_SERVICE}'",
    )
    _bootstrap(
        programs["pg_isready.exe"],
        programs["psql.exe"],
        host,
        port,
        root,
        password,
        report=report,
        stage=stage,
    )
    _report("postgres", f"ensured SCM service on {host}:{port}")
    return True


def sync_litellm_service(
    repo_root: Path,
    program_data: Path,
    *,
    enabled: bool,
    secrets_dir: Path,
    secrets_file: Path,
    decrypt: Callable[[Path], Mapping[str, object]],
    report: stream.Report | None = None,
    stage: str = "rebuild",
) -> bool:
    """Converge the LiteLLM service, answering whether it should exist.

    ``secrets_dir`` is where the decrypted bundle lives and ``secrets_file`` the
    catalogue of key names, so the wrapper reads exactly the files the POSIX
    consumer reads rather than a runtime copy.
    """
    if not repo_root.is_dir():
        raise FileNotFoundError(f"RepoRoot does not exist: {repo_root}")
    if not enabled:
        if misc.service_exists(_LITELLM_SERVICE, report=report, stage=stage):
            misc.remove_nucleus_service(_LITELLM_SERVICE, report=report, stage=stage)
            _report("litellm", f"removed SCM service '{_LITELLM_SERVICE}' (disabled)")
        return False
    system = program_data / "nucleus" / "secrets"
    system.mkdir(parents=True, exist_ok=True)
    _materialise(system, secrets_dir / "system.yml", decrypt)
    binary = _binary("litellm", program_data.parent / "home")
    if binary is None:
        _report(
            "litellm",
            "binary not found; ensure Invoke-UvSetup has installed 'litellm[proxy]'",
        )
        return False
    root = program_data / "nucleus" / "litellm"
    root.mkdir(parents=True, exist_ok=True)
    logs = log_management.system_log_dir(repo_root) / "litellm"
    logs.mkdir(parents=True, exist_ok=True)
    configuration = _link(
        root / "litellm-config.yml",
        repo_root / "src" / "nucleus_ai" / "configs" / "litellm" / "config.yml",
        "nucleus service sync",
        report=report,
        stage=stage,
    )
    _link(
        root / "cline_handler.py",
        repo_root / "src" / "nucleus_ai" / "configs" / "litellm" / "cline_handler.py",
        "nucleus service sync",
        report=report,
        stage=stage,
    )
    host, port = _endpoint(repo_root, "litellm", "127.0.0.1", 4000)
    keys = [
        {"file": entry.name, "env": entry.env_var}
        for entry in misc.litellm_key_specs(secrets_file)
    ]
    command = script_entries.litellm_arguments(
        repo_root,
        binary=binary,
        config_link=configuration,
        port=port,
        host=host,
        stdout_log=logs / "stdout.log",
        stderr_log=logs / "stderr.log",
        # WHY: one JSON document rather than expanded values, so a key name never
        # reaches the PowerShell command line as code.
        key_specs=jsonio.dumps(keys),
        redis=_endpoint(repo_root, "redis", "127.0.0.1", 6379),
    )
    existed = misc.service_exists(_LITELLM_SERVICE, report=report, stage=stage)
    misc.set_nucleus_service(
        _LITELLM_SERVICE,
        f"pwsh.exe {command}",
        "nucleus LiteLLM AI gateway proxy",
        f"Managed LiteLLM proxy for unified AI model access (http://{host}:{port})",
        report=report,
        stage=stage,
    )
    _report(
        "litellm",
        f"{'updated' if existed else 'created'} SCM service '{_LITELLM_SERVICE}'",
    )
    _report("litellm", "ensured SCM service on http://127.0.0.1:4000")
    return True


def _materialise(
    destination: Path, bundle: Path, decrypt: Callable[[Path], Mapping[str, object]]
) -> tuple[Path, ...]:
    """Write each ``env_`` key the decrypted bundle carries into ``destination``.

    A key is written only when its value differs, so a second apply rewrites
    nothing. Only ``env_`` names are keys: the bundle also holds the SSH keys
    and the rclone password, which a service reads from their own paths.

    ``decrypt`` is injected because the identity chain belongs to
    :mod:`nucleus_windows.secrets.decrypt`; a second copy would be the
    duplication this module removes, and injecting it makes this testable.
    """
    if not bundle.is_file():
        return ()
    written: list[Path] = []
    for name, value in decrypt(bundle).items():
        if (
            not name.startswith("env_")
            or not isinstance(value, str)
            or not value.strip()
        ):
            continue
        target = destination / name
        if target.is_file() and target.read_text() == value:
            continue
        target.write_text(value)
        written.append(target)
    return tuple(written)


def _link(
    link: Path,
    source: Path,
    context: str,
    *,
    report: stream.Report | None = None,
    stage: str = "rebuild",
) -> Path:
    """Replace ``link`` with a protected symlink to ``source``.

    A source edit therefore takes effect on the next service restart, which is
    the whole reason the configuration is a link rather than a copy.
    """
    if not source.is_file():
        raise FileNotFoundError(f"config source not found: {source}")
    link.unlink(missing_ok=True)
    link.symlink_to(source)
    small.set_delete_protection(context, link, report=report, stage=stage)
    return link


def _initialise(
    initdb: str,
    data: Path,
    password_file: Path,
    password: str,
    *,
    report: stream.Report | None = None,
    stage: str = "rebuild",
) -> None:
    """Create the data directory, removing the password file even on failure."""
    password_file.parent.mkdir(parents=True, exist_ok=True)
    password_file.write_text(password)
    try:
        completed = _run(
            (initdb, "-D", str(data), *_INITDB, f"--pwfile={password_file}"),
            report=report,
            stage=stage,
        )
        if not completed.ok:
            raise RuntimeError(f"initdb failed with exit code {completed.returncode}")
    finally:
        # WHY: a plaintext password beside the data directory must not outlive
        # the initialisation, successful or not.
        password_file.unlink(missing_ok=True)


def _run(
    argv: tuple[str, ...],
    *,
    report: stream.Report | None = None,
    stage: str = "rebuild",
) -> process.Completed:
    """Run one child and return its status."""
    return stream.run(
        argv,
        display=stream.Display.LIVE,
        label=_LABEL,
        check=False,
        report=report,
        stage=stage,
    )


def _bootstrap(
    ready: str,
    psql: str,
    host: str,
    port: int,
    root: Path,
    password: str,
    *,
    report: stream.Report | None = None,
    stage: str = "rebuild",
) -> None:
    """Create the role and database, then hand their ownership to the role."""
    deadline = 60
    for _ in range(deadline):
        if _run(
            (ready, "-h", host, "-p", str(port), "-q"), report=report, stage=stage
        ).ok:
            break
        time.sleep(1)
    else:
        raise TimeoutError(
            f"PostgreSQL service did not become ready on {host}:{port} within "
            f"{deadline} seconds"
        )
    escaped = password.replace("'", "''")
    script = root / "bootstrap.sql"
    # WHY: ``\\gexec`` is psql's own conditional execution, so the two statements
    # stay idempotent without a second process to read their result.
    script.write_text(
        "SELECT 'CREATE ROLE litellm LOGIN' WHERE NOT EXISTS "
        "(SELECT FROM pg_roles WHERE rolname = 'litellm')\\gexec\n"
        f"ALTER ROLE litellm WITH PASSWORD '{escaped}';\n"
        "SELECT 'CREATE DATABASE litellm OWNER litellm' WHERE NOT EXISTS "
        "(SELECT FROM pg_database WHERE datname = 'litellm')\\gexec\n"
        "ALTER DATABASE litellm OWNER TO litellm;\n"
    )
    try:
        # WHY hidden secret: a failing psql can echo the SQL, which carries the
        # plaintext litellm role password; the exit status alone is reported.
        completed = stream.run(
            (
                psql,
                "-h",
                host,
                "-p",
                str(port),
                "-U",
                "postgres",
                "-d",
                "postgres",
                "-v",
                "ON_ERROR_STOP=1",
                "-f",
                str(script),
            ),
            display=stream.Display.HIDDEN,
            reason=stream.HiddenReason.SECRET,
            label=_LABEL,
            check=False,
            report=report,
            stage=stage,
        )
        if not completed.ok:
            raise RuntimeError(
                f"PostgreSQL bootstrap SQL failed with exit code {completed.returncode}"
            )
    finally:
        # WHY: the script carries the role password, so it must not outlive the
        # bootstrap even when that bootstrap fails.
        script.unlink(missing_ok=True)


def _postgres_programs(program_files: Path) -> dict[str, str] | None:
    """Return the four PostgreSQL programs, or ``None`` unless all are found."""
    found = {name: _binary(name, program_files) for name in _POSTGRES_PROGRAMS}
    if any(value is None for value in found.values()):
        return None
    return {name: value for name, value in found.items() if value is not None}


def _binary(name: str, program_files: Path) -> str | None:
    """Return the absolute path of ``name``, or ``None`` when it is absent.

    A version directory is sorted descending, so the newest install wins.
    """
    on_path = shutil.which(name)
    if on_path is not None:
        return on_path
    root = program_files / "PostgreSQL"
    if not root.is_dir():
        return None
    for version in sorted(
        (item for item in root.iterdir() if item.is_dir()),
        key=lambda item: item.name,
        reverse=True,
    ):
        candidate = version / "bin" / name
        if candidate.is_file():
            return str(candidate)
    return None


def _install(
    package: str, *, report: stream.Report | None = None, stage: str = "rebuild"
) -> None:
    """Install ``package`` from WinGet, which is the only authorised source."""
    if shutil.which("winget") is None:
        raise FileNotFoundError(
            "winget not found; cannot install the package. Install it manually or "
            "run the package DSC step first."
        )
    completed = _run(
        (
            "winget.exe",
            "install",
            "--exact",
            "--id",
            package,
            "--source",
            "winget",
            "--accept-package-agreements",
            "--accept-source-agreements",
        ),
        report=report,
        stage=stage,
    )
    if not completed.ok:
        raise RuntimeError(
            f"winget install of {package} failed with exit code {completed.returncode}"
        )


def _endpoint(
    repo_root: Path, service: str, default_host: str, default_port: int
) -> tuple[str, int]:
    """Return the service's default endpoint, falling back to the documented one."""
    path = repo_root / "src" / "nucleus_svc" / "services.json"
    if not path.is_file():
        return default_host, default_port
    try:
        declaration = jsonio.read(path)
    except ValueError:
        return default_host, default_port
    if not isinstance(declaration, dict):
        return default_host, default_port
    declared = _object(_object(_object(declaration).get(service)).get("network")).get(
        "default"
    )
    if not isinstance(declared, dict):
        return default_host, default_port
    fields = _object(declared)
    host, port = fields.get("host"), fields.get("port")
    if not isinstance(host, str) or not isinstance(port, int):
        return default_host, default_port
    return host, port


def _object(value: object) -> Mapping[str, object]:
    """Return ``value`` as an object, or an empty one when it is not."""
    if not isinstance(value, dict):
        return {}
    # WHY: narrowing a ``Mapping`` drops its key and value arguments, which the
    # decoded JSON already carries.
    return cast("Mapping[str, object]", value)


def _secret(path: Path, message: str) -> str:
    """Return the trimmed secret at ``path``, or fail with ``message``.

    A missing secret is a hard error: inventing a default would let a service
    start with a credential nobody intended.
    """
    found = path.read_text().strip() if path.is_file() else ""
    if not found:
        raise ValueError(message)
    return found


def _report(command: str, message: str, level: Level | None = None) -> None:
    """Write one console line for ``message`` at ``level``."""
    output.emit(
        command,
        message,
        level=level,
        palette=output.palette(),
        stdout=sys.stdout,
        stderr=sys.stderr,
    )
