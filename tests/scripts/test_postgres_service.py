"""Contract tests for the native Postgres service and its LiteLLM wiring.

The tests pin the ``services.json`` entry, the module structure, the password
catalog state, and the LiteLLM database settings.
"""

import json
import re
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import cast

import pytest
import yaml

from tests.scripts_support import REPO_ROOT, capture, require_tool

"""Public API of this test module (empty)."""
__all__ = ()

"""The centralized service registry."""
_SERVICES_JSON = REPO_ROOT / "src/nucleus_svc/services.json"

"""The shared Postgres module."""
_POSTGRES_NIX = REPO_ROOT / "src/nucleus_svc/postgres.nix"

"""The shared LiteLLM configuration."""
_LITELLM_CONFIG = REPO_ROOT / "src/nucleus_ai/configs/litellm/config.yml"

"""The env secret catalog."""
_ENV_SECRETS_JSON = REPO_ROOT / "src/nucleus/environment/env-secrets.json"

"""An inline password or passwd literal in Nix code."""
_PASSWORD_LITERAL = re.compile(r"""(?i)\b(password|passwd)\s*=\s*["'][^"']+["']""")

"""An inline POSTGRES_PASSWORD literal in Nix code."""
_POSTGRES_PASSWORD_LITERAL = re.compile(r"(?i)\bPOSTGRES_PASSWORD\s*=\s*[^\s$]")

"""The secret-path reference both POSIX arms read the Postgres password from."""
_POSTGRES_SECRET_PATH = "config.sops.secrets.env_postgres_password.path"

"""The psql-variable role password statement both POSIX arms run."""
_ALTER_ROLE_PASSWORD = "ALTER ROLE litellm WITH LOGIN PASSWORD :'litellm_password';"


def _mapping(value: object) -> Mapping[str, object]:
    """Return ``value`` as a mapping, or an empty mapping when absent."""
    return cast("Mapping[str, object]", value) if isinstance(value, Mapping) else {}


def _json_object(path: Path) -> Mapping[str, object]:
    """Parse a JSON object file and return its mapping."""
    parsed: object = json.loads(path.read_text(encoding="utf-8"))
    assert isinstance(parsed, Mapping), f"{path}: expected a JSON object"
    return cast("Mapping[str, object]", parsed)


def _postgres_network() -> Mapping[str, object]:
    """Return the postgres default network mapping."""
    postgres = _mapping(_json_object(_SERVICES_JSON).get("postgres"))
    return _mapping(_mapping(postgres.get("network")).get("default"))


def _postgres_host(name: str) -> Mapping[str, object]:
    """Return one host entry of the postgres service."""
    postgres = _mapping(_json_object(_SERVICES_JSON).get("postgres"))
    hosts = _mapping(postgres.get("hosts"))
    return _mapping(hosts.get(name))


def _postgres_text() -> str:
    """Return the postgres module source text."""
    return _POSTGRES_NIX.read_text(encoding="utf-8")


def _code_lines(text: str) -> str:
    """Return the lines of a Nix fragment that are not full-line comments."""
    return "\n".join(
        line for line in text.splitlines() if not line.lstrip().startswith("#")
    )


def _posix_arms(text: str) -> tuple[str, str]:
    """Return the launchd and NixOS arm source slices of the module."""
    launchd_start = text.find('launchd.daemons."postgres"')
    nixos_start = text.find("services.postgresql = {")
    assert launchd_start != -1, "postgres module has no launchd daemon"
    assert nixos_start != -1, "postgres module has no services.postgresql branch"
    assert launchd_start < nixos_start, "launchd arm must precede the NixOS arm"
    return text[launchd_start:nixos_start], text[nixos_start:]


def _inline_password_hits(text: str) -> list[str]:
    """Return numbered lines carrying an inline password literal."""
    hits: list[str] = []
    for number, line in enumerate(text.splitlines(), start=1):
        code = line.split("#", maxsplit=1)[0]
        if _PASSWORD_LITERAL.search(code):
            hits.append(f"{number}:{line.rstrip()}")
        if _POSTGRES_PASSWORD_LITERAL.search(code):
            hits.append(f"{number}:{line.rstrip()}")
    return hits


def _secret_names() -> tuple[str, ...]:
    """Return every secret name in the env secret catalog."""
    document = _json_object(_ENV_SECRETS_JSON)
    secrets = document.get("secrets")
    if not isinstance(secrets, list):
        return ()
    names: list[str] = []
    for secret in secrets:
        if isinstance(secret, Mapping):
            name = cast("Mapping[str, object]", secret).get("name")
            if isinstance(name, str):
                names.append(name)
    return tuple(names)


def _litellm_general_settings() -> Mapping[str, object]:
    """Return the LiteLLM general_settings mapping."""
    loaded: object = yaml.safe_load(_LITELLM_CONFIG.read_text(encoding="utf-8"))
    assert isinstance(loaded, Mapping), f"{_LITELLM_CONFIG} is not a YAML mapping"
    config = cast("Mapping[str, object]", loaded)
    return _mapping(config.get("general_settings"))


def test_postgres_service_entry_has_loopback_host() -> None:
    """The postgres service entry uses 127.0.0.1."""
    host = _postgres_network().get("host", "MISSING")
    assert host == "127.0.0.1", f"got [{host}]"


def test_postgres_service_entry_has_port_5432() -> None:
    """The postgres service entry uses port 5432."""
    port = _postgres_network().get("port", "MISSING")
    assert str(port) == "5432", f"got [{port}]"


def test_postgres_service_entry_declares_tcp_protocol() -> None:
    """The postgres service entry declares tcp."""
    protocol = _postgres_network().get("protocol", "MISSING")
    assert protocol == "tcp", f"got [{protocol}]"


def test_postgres_macbook_host_is_system_launchd_service() -> None:
    """The MacBook postgres host is a system launchd service."""
    host = _postgres_host("MacBook")
    kind = host.get("type", "MISSING")
    scope = host.get("scope", "MISSING")
    assert kind == "macos-launchctl" and scope == "system", (
        f"got [MacBook:{kind}:{scope}]"
    )


def test_postgres_nixos_host_is_system_systemd_service() -> None:
    """The NixOS postgres host is a system systemd service."""
    host = _postgres_host("NixOS")
    kind = host.get("type", "MISSING")
    scope = host.get("scope", "MISSING")
    assert kind == "nixos-systemctl" and scope == "system", (
        f"got [NixOS:{kind}:{scope}]"
    )


def test_postgres_windows_host_is_system_native_service() -> None:
    """The Windows postgres host is a system native service."""
    host = _postgres_host("Windows")
    kind = host.get("type", "MISSING")
    scope = host.get("scope", "MISSING")
    assert kind == "windows-native" and scope == "system", (
        f"got [Windows:{kind}:{scope}]"
    )


def test_postgres_module_exists() -> None:
    """The postgres module file exists."""
    assert _POSTGRES_NIX.is_file(), f"missing {_POSTGRES_NIX}"


@pytest.mark.skipif(sys.platform == "win32", reason="Nix is unavailable on Windows")
def test_postgres_module_parses_as_nix() -> None:
    """The postgres module parses with nix-instantiate."""
    nix_instantiate = require_tool("nix-instantiate")
    completed = capture(
        (nix_instantiate, "--parse", str(_POSTGRES_NIX)),
        cwd=REPO_ROOT,
    )
    assert completed.returncode == 0, "nix-instantiate --parse failed"


def test_postgres_module_enables_launchd_on_darwin_through_option_gate() -> None:
    """The module gates its launchd daemon on the launchd option."""
    text = _postgres_text()
    ok = "hasLaunchdDaemonsOption" in text and 'launchd.daemons."postgres"' in text
    assert ok, "missing launchd daemon gate/body"


def test_postgres_module_enables_postgresql_on_linux_through_option_gate() -> None:
    """The module gates its postgresql service on the option."""
    text = _postgres_text()
    ok = "hasPostgresqlOption" in text and "services.postgresql" in text
    assert ok, "missing postgresql option gate/body"


def test_postgres_module_uses_system_root_data_directory_on_darwin() -> None:
    """The module uses the SYSTEM root data directory and postgres package."""
    text = _postgres_text()
    ok = (
        "/Library/Application Support/nucleus/postgres" in text
        and "postgresql_18" in text
    )
    assert ok, "missing SYSTEM root data dir or postgres package"


def test_postgres_module_routes_logs_under_system_log_dir() -> None:
    """The module routes stdout and stderr under the system log dir."""
    text = _postgres_text()
    ok = (
        'StandardOutPath = "' in text
        and 'StandardErrorPath = "' in text
        and "/postgres/stdout.log" in text
        and "/postgres/stderr.log" in text
    )
    assert ok, "missing system log dir wiring"


def test_postgres_module_contains_no_inline_password_literal() -> None:
    """The postgres module contains no inline password literal."""
    hits = _inline_password_hits(_postgres_text())
    assert not hits, "\n".join(hits)


def test_postgres_password_is_catalogued_and_wired_in_both_posix_arms() -> None:
    """The catalog declares the password and each POSIX arm reads its path."""
    assert "env_postgres_password" in _secret_names(), (
        "env-secrets.json does not declare env_postgres_password"
    )
    text = _postgres_text()
    launchd_arm, nixos_arm = _posix_arms(text)
    for name, arm in (("launchd", launchd_arm), ("nixos", nixos_arm)):
        code = _code_lines(arm)
        count = code.count(_POSTGRES_SECRET_PATH)
        assert count == 1, (
            f"{name} arm references {_POSTGRES_SECRET_PATH} {count} times in code"
        )
    total = _code_lines(text).count(_POSTGRES_SECRET_PATH)
    assert total == 2, f"expected two Postgres secret path reads, got {total}"


def test_postgres_posix_arms_quote_the_role_password_with_a_psql_variable() -> None:
    """Both POSIX arms run the psql-variable role password statement."""
    launchd_arm, nixos_arm = _posix_arms(_postgres_text())
    for name, arm in (("launchd", launchd_arm), ("nixos", nixos_arm)):
        code = _code_lines(arm)
        assert _ALTER_ROLE_PASSWORD in code, (
            f"{name} arm lacks the psql-variable ALTER ROLE statement"
        )
        assert re.search(r'-v litellm_password="\$_[A-Za-z0-9_]+"', code), (
            f"{name} arm does not pass the secret through -v litellm_password"
        )
        assert re.search(
            r"_litellm_pw=\$\(cat \$\{config\.sops\.secrets\.env_postgres_password\.path\}\) \|\| exit 1",
            code,
        ), f"{name} arm does not fail when the secret cannot be read"
        assert 'if [ -z "$_litellm_pw" ]; then' in code, (
            f"{name} arm does not reject an empty secret"
        )


def test_postgres_nixos_secret_grants_postgres_group_read() -> None:
    """The NixOS arm makes the Postgres secret readable by group postgres."""
    _, nixos_arm = _posix_arms(_postgres_text())
    code = _code_lines(nixos_arm)
    assert "sops.secrets.env_postgres_password" in code, (
        "NixOS arm does not override the Postgres secret entry"
    )
    assert 'owner = lib.mkForce "litellm";' in code, (
        "NixOS arm does not keep litellm as the secret owner"
    )
    assert 'group = lib.mkForce "postgres";' in code, (
        "NixOS arm does not grant group postgres on the secret"
    )
    assert 'mode = lib.mkForce "0440";' in code, (
        "NixOS arm does not set the secret mode to 0440"
    )


def test_postgres_module_does_not_describe_password_sync_as_deferred() -> None:
    """The Postgres module does not claim password sync is deferred."""
    assert "Password sync is deferred" not in _postgres_text(), (
        "Postgres module still claims password sync is deferred"
    )


def test_litellm_database_url_uses_environment_indirection() -> None:
    """LiteLLM points database_url at the DATABASE_URL environment variable."""
    url = _litellm_general_settings().get("database_url", "MISSING")
    assert url == "os.environ/DATABASE_URL", f"got [{url}]"


def test_litellm_leaves_db_model_storage_off() -> None:
    """LiteLLM leaves DB model storage off."""
    # WHY ABSENT/False/false: litellm 1.109.0 proxy_server.py:5946 turns DB model
    # storage on only for a literal True, so absent and false both leave it off.
    value = _litellm_general_settings().get("store_model_in_db", "ABSENT")
    shown = str(value)
    assert shown in ("ABSENT", "False", "false"), f"got [{shown}]"
