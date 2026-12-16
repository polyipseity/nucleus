#!/usr/bin/env bash
# Tests for the LiteLLM config in src/modules/configs/litellm/config.yml.
#
# Cooldown assertions pin the state left behind after cooldown_handler.py (the
# _is_cooldown_required monkey-patch) was deleted in favour of litellm's native
# per-deployment allowed_fails_policy:
#   1. litellm_settings no longer registers a cooldown callback;
#   2. the CommandCode deployment's allowed_fails_policy lives in the
#      deployment's own top-level model_info.
#
# (2) is asserted structurally, not by presence, because placement decides
# effect: litellm 1.100.1 reads the policy only from the deployment's own
# model_info (router_utils/cooldown_handlers.py::_get_deployment_cooldown_policy),
# so the identical key under litellm_params is silently inert.
#
# Cline assertions pin the deployed model id and its `cline/` routing prefix;
# without the prefix litellm sends `cline-pass/...` to the OpenAI provider with
# no matching base URL.
#
# Run with: bash tests/scripts/litellm-config-tests.sh
set -euo pipefail

SCRIPT_DIR="$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd -P)"
# shellcheck source=./test-lib.sh
. "$SCRIPT_DIR/test-lib.sh"

REPO_ROOT="$(CDPATH='' cd -- "$SCRIPT_DIR/../.." && pwd)"
readonly REPO_ROOT
CONFIG_YML="$REPO_ROOT/src/modules/configs/litellm/config.yml"
readonly CONFIG_YML
EXPECTED_CLINE_MODEL='cline/cline-pass/deepseek-v4.1-flash-1017'
readonly EXPECTED_CLINE_MODEL
OVERRIDES="$REPO_ROOT/src/modules/packages/nixpkgs-overrides.nix"
readonly OVERRIDES

require_command uv "litellm config tests parse config.yml with Python"
if ! project_python -c "import yaml" 2>/dev/null; then
  assert_fail "prerequisite: PyYAML" "PyYAML is required to parse config.yml"
  finish_tests
fi

# Count litellm_settings.callbacks entries. Prints 0 when the key is absent.
callbacks_count() {
  project_python -c "
import sys, yaml
cfg = yaml.safe_load(open(sys.argv[1]))
print(len((cfg.get('litellm_settings') or {}).get('callbacks') or []))
" "$CONFIG_YML"
}

# Read a path out of the CommandCode deployment entry, or report why not.
commandcode_field() { # <top-level key> <litellm_params key>
  project_python -c "
import sys, yaml
cfg = yaml.safe_load(open(sys.argv[1]))
matches = [
    m for m in cfg.get('model_list', [])
    if (m.get('litellm_params') or {}).get('model') == 'openai/deepseek/deepseek-v4.1-flash'
]
if len(matches) != 1:
    print('NO-MATCH')
    raise SystemExit(0)
entry = matches[0]
top_level = entry.get(sys.argv[2]) or {}
nested = (entry.get('litellm_params') or {}).get(sys.argv[3]) or {}
policy = top_level.get('allowed_fails_policy') or {}
print(policy.get('BadRequestErrorAllowedFails', 'MISSING'))
print('present' if nested.get('allowed_fails_policy') is not None else 'absent')
" "$CONFIG_YML" "$1" "$2"
}

# Read the model of the Cline deployment, keyed by its API base. Prints NO-MATCH
# unless exactly one deployment uses that base, so a missing or duplicated entry
# cannot pass either Cline assertion.
cline_model() {
  project_python -c "
import sys, yaml
cfg = yaml.safe_load(open(sys.argv[1]))
matches = [
    m for m in cfg.get('model_list', [])
    if (m.get('litellm_params') or {}).get('api_base') == 'https://api.cline.bot/api/v1'
]
if len(matches) != 1:
    print('NO-MATCH')
    raise SystemExit(0)
print((matches[0].get('litellm_params') or {}).get('model', 'MISSING'))
" "$CONFIG_YML"
}

section "litellm-config" "cooldown configuration"

callbacks="$(callbacks_count)"
if [ "$callbacks" = "0" ]; then
  assert_pass "litellm_settings registers no callbacks entry"
else
  assert_fail "litellm_settings registers no callbacks entry" "callbacks count=$callbacks"
fi

fields="$(commandcode_field model_info litellm_params)"
allowed_fails="$(printf '%s\n' "$fields" | sed -n '1p')"
sibling="$(printf '%s\n' "$fields" | sed -n '2p')"

if [ "$allowed_fails" = "0" ]; then
  assert_pass "CommandCode allowed_fails_policy.BadRequestErrorAllowedFails is 0 in the deployment model_info"
else
  assert_fail "CommandCode allowed_fails_policy.BadRequestErrorAllowedFails is 0 in the deployment model_info" "got [$allowed_fails] from [$(printf '%s' "$fields" | tr '\n' ' ')]"
fi

if [ "$sibling" = "absent" ]; then
  assert_pass "CommandCode carries no inert allowed_fails_policy under litellm_params"
else
  assert_fail "CommandCode carries no inert allowed_fails_policy under litellm_params" "got [$sibling]"
fi

if [ ! -e "$REPO_ROOT/src/modules/configs/litellm/cooldown_handler.py" ]; then
  assert_pass "cooldown_handler.py is gone"
else
  assert_fail "cooldown_handler.py is gone" "file still present"
fi

section "litellm-config" "Cline deployment"

cline_model_value="$(cline_model)"
if [ "$cline_model_value" = "$EXPECTED_CLINE_MODEL" ]; then
  assert_pass "Cline deployment model is $EXPECTED_CLINE_MODEL"
else
  assert_fail "Cline deployment model is $EXPECTED_CLINE_MODEL" "got [$cline_model_value]"
fi

case "$cline_model_value" in
cline/*)
  assert_pass "Cline deployment model keeps the cline/ provider prefix"
  ;;
*)
  assert_fail "Cline deployment model keeps the cline/ provider prefix" "got [$cline_model_value]; without cline/ the custom handler is not selected"
  ;;
esac

section "litellm-config" "provider-affinity header"

session_hits="$(grep -n 'x-opencode-session' "$CONFIG_YML" || true)"
if [ -n "$session_hits" ]; then
  assert_fail "config declares no literal x-opencode-session header" "$session_hits"
else
  assert_pass "config declares no literal x-opencode-session header"
fi

accepted_hits="$(grep -n 'Accepted' "$CONFIG_YML" || true)"
if [ -n "$accepted_hits" ]; then
  assert_fail "no comment claims an accepted tradeoff" "$accepted_hits"
else
  assert_pass "no comment claims an accepted tradeoff"
fi

override_hits="$(grep -n 'x-opencode-session' "$OVERRIDES" || true)"
if [ -n "$override_hits" ]; then
  assert_fail "the nixpkgs override does not mention the header" "$override_hits"
else
  assert_pass "the nixpkgs override does not mention the header"
fi

section "litellm-config" "postgres control plane"

database_url="$(project_python -c "
import sys, yaml
cfg = yaml.safe_load(open(sys.argv[1]))
print((cfg.get('general_settings') or {}).get('database_url', 'MISSING'))
" "$CONFIG_YML")"
if [ "$database_url" = "os.environ/DATABASE_URL" ]; then
  assert_pass "general_settings.database_url uses env indirection"
else
  assert_fail "general_settings.database_url uses env indirection" "got [$database_url]"
fi

store_model_in_db="$(project_python -c "
import sys, yaml
cfg = yaml.safe_load(open(sys.argv[1]))
print((cfg.get('general_settings') or {}).get('store_model_in_db', 'ABSENT'))
" "$CONFIG_YML")"
# Models stay declarative in config.yml; DATABASE_URL is wired for virtual keys and
# spend tracking only. litellm 1.109.0 proxy_server.py:5946 enables DB model storage
# only on a literal True ("general_settings.get(..., False) is True"), so an absent
# key and an explicit false both leave it off. Absence is the shape the config ships.
if [ "$store_model_in_db" = "ABSENT" ] || [ "$store_model_in_db" = "False" ] || [ "$store_model_in_db" = "false" ]; then
  assert_pass "general_settings leaves DB model storage off"
else
  assert_fail "general_settings leaves DB model storage off" "got [$store_model_in_db]"
fi

finish_tests
