"""The LiteLLM alias extractor's output over the live and fixture configurations."""

import json
from collections.abc import Mapping
from pathlib import Path
from typing import cast

from nucleus_ai import litellm_aliases
from tests.scripts_support import REPO_ROOT, project_python

"""Public API of this test module (empty)."""
__all__ = ()

"""The alias extractor module under test, as ``python -m`` spells it."""
_MODULE = "nucleus_ai.litellm_aliases"

"""The expected module file for the importability guard."""
_MODULE_FILE = REPO_ROOT / "src" / "nucleus_ai" / "litellm_aliases.py"

"""The live LiteLLM configuration."""
_LIVE_CONFIG = REPO_ROOT / "src/nucleus_ai/configs/litellm/config.yml"


def _run_aliases(tmp_path: Path, yaml_text: str) -> tuple[int, dict[str, object], str]:
    """Run the extractor on one YAML fixture and return status, JSON, and stderr."""
    config = tmp_path / "config.yml"
    config.write_text(yaml_text, encoding="utf-8")
    completed = project_python(("-m", _MODULE, "--config", str(config)))
    if completed.returncode != 0:
        return completed.returncode, {}, completed.stderr
    parsed: object = json.loads(completed.stdout)
    assert isinstance(parsed, dict), completed.stdout
    return completed.returncode, cast("dict[str, object]", parsed), completed.stderr


def _limits(output: Mapping[str, object], alias: str) -> tuple[object, object]:
    """Return one alias's input and output token limits."""
    row = output[alias]
    assert isinstance(row, Mapping), str(row)
    typed = cast("Mapping[str, object]", row)
    return typed["maxInputTokens"], typed["maxOutputTokens"]


def test_the_aliases_module_is_importable_and_exposes_main() -> None:
    """The module lives in nucleus_ai and exports the callable API."""
    assert Path(litellm_aliases.__file__).resolve() == _MODULE_FILE
    assert isinstance(litellm_aliases.__all__, tuple)
    assert issubclass(litellm_aliases.AliasError, ValueError)
    assert callable(litellm_aliases.main)
    assert callable(litellm_aliases.parse_args)


def test_live_config_exposes_the_two_current_aliases() -> None:
    """The live configuration exits zero and reports both alias limits."""
    completed = project_python(("-m", _MODULE, "--config", str(_LIVE_CONFIG)))
    assert completed.returncode == 0, (
        f"rc={completed.returncode} stderr={completed.stderr}"
    )
    output: object = json.loads(completed.stdout)
    assert isinstance(output, dict), completed.stdout
    aliases = cast("dict[str, object]", output)
    assert _limits(aliases, "default") == (256000, 16000), completed.stdout
    assert _limits(aliases, "default-free") == (256000, 16000), completed.stdout
    assert len(aliases) == 2, f"count={len(aliases)} output={completed.stdout}"


def test_commented_only_alias_is_absent(tmp_path: Path) -> None:
    """An alias that exists only in comments is not emitted."""
    rc, output, stderr = _run_aliases(
        tmp_path,
        "model_list:\n"
        "  # - model_name: ghost\n"
        "  #   litellm_params:\n"
        "  #     model: openai/ghost\n"
        "  #     model_info:\n"
        "  #       max_input_tokens: 1\n"
        "  #       max_output_tokens: 2\n"
        "  - model_name: real\n"
        "    litellm_params:\n"
        "      model: openai/real\n"
        "      model_info:\n"
        "        max_input_tokens: 100\n"
        "        max_output_tokens: 200\n",
    )
    assert rc == 0 and _limits(output, "real") == (100, 200), (
        f"rc={rc} out={output} err={stderr}"
    )
    assert "ghost" not in output, output


def test_null_limits_are_reported_as_json_null(tmp_path: Path) -> None:
    """Missing limits remain explicit nulls, including a partial declaration."""
    rc, output, stderr = _run_aliases(
        tmp_path,
        "model_list:\n"
        "  - model_name: no-limits\n"
        "    litellm_params:\n"
        "      model: cline/no-limits\n"
        "    model_info:\n"
        "      health_check_max_tokens: 500\n"
        "  - model_name: partial\n"
        "    litellm_params:\n"
        "      model: openai/partial\n"
        "      model_info:\n"
        "        max_input_tokens: 4096\n",
    )
    assert rc == 0, f"rc={rc} stderr={stderr}"
    assert _limits(output, "no-limits") == (None, None), output
    assert _limits(output, "partial") == (4096, None), output


def test_differing_numeric_limits_reconcile_to_maximum(tmp_path: Path) -> None:
    """Multiple deployments of one alias take the maximum of each limit."""
    rc, output, stderr = _run_aliases(
        tmp_path,
        "model_list:\n"
        "  - model_name: default\n"
        "    litellm_params:\n"
        "      model: openai/a\n"
        "      model_info:\n"
        "        max_input_tokens: 256000\n"
        "        max_output_tokens: 16000\n"
        "  - model_name: default\n"
        "    litellm_params:\n"
        "      model: openai/b\n"
        "      model_info:\n"
        "        max_input_tokens: 128000\n"
        "        max_output_tokens: 32000\n",
    )
    assert rc == 0 and _limits(output, "default") == (256000, 32000), (
        f"rc={rc} err={stderr} out={output}"
    )


def test_in_deployment_conflicting_limits_fail_and_name_deployment(
    tmp_path: Path,
) -> None:
    """Conflicting limits inside one deployment exit non-zero and name it."""
    config = tmp_path / "conflict.yml"
    config.write_text(
        "model_list:\n"
        "  - model_name: default\n"
        "    litellm_params:\n"
        "      model: openai/a\n"
        "      model_info:\n"
        "        max_input_tokens: 256000\n"
        "    model_info:\n"
        "      max_input_tokens: 128000\n",
        encoding="utf-8",
    )
    completed = project_python(("-m", _MODULE, "--config", str(config)))
    assert completed.returncode != 0, f"rc=0 out={completed.stdout}"
    assert "conflicting max_input_tokens values" in completed.stderr, completed.stderr
    assert "default (openai/a)" in completed.stderr, completed.stderr


def test_default_config_path_resolves_from_repo_root() -> None:
    """Omitting ``--config`` reads the tracked configuration relative to the repo."""
    completed = project_python(("-m", _MODULE), cwd=REPO_ROOT)
    assert completed.returncode == 0, (
        f"rc={completed.returncode} err={completed.stderr}"
    )
    output: object = json.loads(completed.stdout)
    assert isinstance(output, dict) and "default" in output and "default-free" in output
