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
_SERVICES_JSON = REPO_ROOT / "src/modules/services.json"

"""The shared Postgres module."""
_POSTGRES_NIX = REPO_ROOT / "src/modules/postgres.nix"

"""The shared LiteLLM configuration."""
_LITELLM_CONFIG = REPO_ROOT / "src/modules/configs/litellm/config.yml"

"""The env secret catalog."""
_ENV_SECRETS_JSON = REPO_ROOT / "src/modules/env/env-secrets.json"

"""An inline password or passwd literal in Nix code."""
_PASSWORD_LITERAL = re.compile(r"""(?i)\b(password|passwd)\s*=\s*["'][^"']+["']""")

"""An inline POSTGRES_PASSWORD literal in Nix code."""
_POSTGRES_PASSWORD_LITERAL = re.compile(r"(?i)\bPOSTGRES_PASSWORD\s*=\s*[^\s$]")

"""A secret-catalog reference to the Postgres password in Nix code."""
_MODULE_POSTGRES_SECRET = re.compile(
    r"env_postgres_password|POSTGRES_PASSWORD|sops\.secrets\..*postgres"
)

"""The deferred password-sync note in the Postgres module."""
_DEFERRED_NOTE = "Password sync is deferred until env_postgres_password exists"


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


def test_postgres_password_wiring_matches_catalog_state() -> None:
    """The password is catalog-referenced or explicitly deferred in the module."""
    text = _postgres_text()
    catalog = "yes" if "env_postgres_password" in _secret_names() else "no"
    refs = "yes" if _MODULE_POSTGRES_SECRET.search(text) else "no"
    wired = catalog == "yes" and refs == "yes"
    deferred = catalog == "no" and _DEFERRED_NOTE in text
    assert wired or deferred, (
        f"catalog_has_pg_password={catalog} module_refs_pg_secret={refs}"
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
