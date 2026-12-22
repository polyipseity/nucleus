"""The LiteLLM configuration's cooldown, Cline, affinity, and control-plane settings.

Cooldown state belongs in the deployment's own top-level ``model_info``, where
litellm's router reads it, rather than in a callbacks module or a sibling key
under ``litellm_params``.
"""

from collections.abc import Mapping
from typing import cast

import yaml

from tests.scripts_support import REPO_ROOT

"""Public API of this test module (empty)."""
__all__ = ()

"""The LiteLLM configuration under test."""
_CONFIG_YML = REPO_ROOT / "src/nucleus_ai/configs/litellm/config.yml"

"""The nixpkgs override beside the configuration."""
_OVERRIDES = REPO_ROOT / "src/nucleus_packages/nixpkgs-overrides.nix"

"""The Cline deployment's expected routed model id."""
_EXPECTED_CLINE_MODEL = "cline/cline-pass/deepseek-v4.1-flash-1017"

"""The CommandCode deployment's model spelling."""
_COMMANDCODE_MODEL = "openai/deepseek/deepseek-v4.1-flash"

"""The Cline API base that uniquely identifies its deployment."""
_CLINE_API_BASE = "https://api.cline.bot/api/v1"


def _config() -> Mapping[str, object]:
    """Return the parsed LiteLLM configuration as a mapping."""
    loaded: object = yaml.safe_load(_CONFIG_YML.read_text(encoding="utf-8"))
    assert isinstance(loaded, Mapping), f"{_CONFIG_YML} is not a YAML mapping"
    return cast("Mapping[str, object]", loaded)


def _model_rows() -> list[Mapping[str, object]]:
    """Return every model_list deployment row as a mapping."""
    raw = _config().get("model_list", [])
    assert isinstance(raw, list), "model_list is not a list"
    rows: list[Mapping[str, object]] = []
    for row in raw:
        assert isinstance(row, Mapping), "model_list entry is not a mapping"
        rows.append(cast("Mapping[str, object]", row))
    return rows


def _mapping(value: object) -> Mapping[str, object]:
    """Return ``value`` as a mapping, or an empty mapping when absent."""
    return cast("Mapping[str, object]", value) if isinstance(value, Mapping) else {}


def test_litellm_settings_registers_no_callbacks() -> None:
    """The callback monkey-patch is gone, so no callbacks entry remains."""
    settings = _mapping(_config().get("litellm_settings"))
    callbacks = settings.get("callbacks") or []
    assert isinstance(callbacks, list) and len(callbacks) == 0, (
        f"callbacks count={len(callbacks) if isinstance(callbacks, list) else callbacks}"
    )


def test_commandcode_policy_lives_in_top_level_model_info() -> None:
    """CommandCode's allowed-fails policy sits in its deployment's model_info."""
    matches = [
        row
        for row in _model_rows()
        if _mapping(row.get("litellm_params")).get("model") == _COMMANDCODE_MODEL
    ]
    assert len(matches) == 1, f"CommandCode deployment matches={len(matches)}"
    entry = matches[0]
    policy = _mapping(_mapping(entry.get("model_info")).get("allowed_fails_policy"))
    allowed_fails = policy.get("BadRequestErrorAllowedFails", "MISSING")
    assert allowed_fails == 0, f"got [{allowed_fails}]"

    nested = _mapping(_mapping(entry.get("litellm_params")).get("model_info"))
    sibling = nested.get("allowed_fails_policy")
    assert sibling is None, (
        f"CommandCode carries an inert policy under litellm_params: {sibling}"
    )


def test_cooldown_handler_module_is_gone() -> None:
    """The deleted cooldown callback module is absent from the config directory."""
    handler = REPO_ROOT / "src/nucleus_ai/configs/litellm/cooldown_handler.py"
    assert not handler.exists(), f"{handler} file still present"


def test_cline_deployment_model_and_prefix() -> None:
    """One deployment uses the Cline base, the pinned model, and the cline prefix."""
    matches = [
        row
        for row in _model_rows()
        if _mapping(row.get("litellm_params")).get("api_base") == _CLINE_API_BASE
    ]
    assert len(matches) == 1, f"Cline deployment matches={len(matches)}"
    model = _mapping(matches[0].get("litellm_params")).get("model")
    assert model == _EXPECTED_CLINE_MODEL, f"got [{model}]"
    assert isinstance(model, str) and model.startswith("cline/"), (
        f"got [{model}]; without cline/ the custom handler is not selected"
    )


def test_provider_affinity_header_is_not_declared() -> None:
    """Neither the config nor the nixpkgs override mentions the session header."""
    config_text = _CONFIG_YML.read_text(encoding="utf-8")
    overrides_text = _OVERRIDES.read_text(encoding="utf-8")
    assert "x-opencode-session" not in config_text, "config declares the header"
    assert "Accepted" not in config_text, "config claims an accepted tradeoff"
    assert "x-opencode-session" not in overrides_text, "override mentions the header"


def test_postgres_control_plane_uses_env_indirection_and_keeps_models_declarative() -> (
    None
):
    """DATABASE_URL stays indirect and DB-backed model storage stays off."""
    settings = _mapping(_config().get("general_settings"))
    database_url = settings.get("database_url", "MISSING")
    assert database_url == "os.environ/DATABASE_URL", f"got [{database_url}]"
    store_model = settings.get("store_model_in_db", "ABSENT")
    assert store_model in ("ABSENT", False), f"got [{store_model}]"
