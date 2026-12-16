#!/usr/bin/env bash
# Tests for src/scripts/agents/merge-harness-models.py (Task B2).
set -euo pipefail

SCRIPT_DIR="$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd -P)"
REPO_ROOT="$(CDPATH='' cd -- "$SCRIPT_DIR/../.." && pwd -P)"
readonly SCRIPT_DIR REPO_ROOT
# shellcheck source=tests/scripts/test-lib.sh
. "$SCRIPT_DIR/test-lib.sh"

init_test_state
ensure_safe_rm_env

require_command uv "merge-harness-models.py is a Python script"

MERGE_PY="$REPO_ROOT/src/scripts/agents/merge-harness-models.py"
readonly MERGE_PY

WORK="$(mktemp -d)"
readonly WORK
# shellcheck disable=SC2064 # reason: WORK is readonly and resolved at trap-install time
trap "rm -rf '$WORK'" EXIT

json_get() {
  local file="$1"
  local expr="$2"
  project_python - "$file" "$expr" <<'PY'
import json, sys
path, expr = sys.argv[1], sys.argv[2]
with open(path, encoding='utf-8') as f:
    data = json.load(f)
cur = data
for part in expr.split('.'):
    if part == '':
        continue
    if isinstance(cur, list):
        cur = cur[int(part)]
    else:
        cur = cur[part]
print(json.dumps(cur, sort_keys=True))
PY
}

run_merge() {
  local registry="$1"
  local home_dir="$2"
  local out="$3"
  local err="$4"
  shift 4
  set +e
  project_python "$MERGE_PY" --registry "$registry" --home "$home_dir" --repo-root "$REPO_ROOT" "$@" >"$out" 2>"$err"
  local rc=$?
  set -e
  printf '%s' "$rc"
}

# ---- JSON format -----------------------------------------------------------

json_home="$WORK/json-home"
json_registry="$WORK/json-registry.json"
json_payload="$WORK/json-payload.json"
json_target="$json_home/.config/harness/config.json"
mkdir -p "$(dirname "$json_target")"

cat >"$json_payload" <<'JSON'
{
  "baseUrl": "http://127.0.0.1:4000/v1",
  "models": {
    "default": {
      "maxInputTokens": 256000,
      "maxOutputTokens": 16000
    }
  }
}
JSON

cat >"$json_registry" <<'JSON'
{
  "$schema": "../../src/modules/configs/harness-models.schema.json",
  "version": 1,
  "harnesses": [
    {
      "harness": "json-harness",
      "path": "~/.config/harness/config.json",
      "format": "json",
      "slot": { "kind": "dotted-key", "path": "providers.litellm" },
      "payload": "tests/fixtures/does-not-matter.json"
    }
  ]
}
JSON

project_python - "$json_registry" "$json_payload" <<'PY'
import json, sys
reg, payload = sys.argv[1], sys.argv[2]
d = json.load(open(reg))
d['harnesses'][0]['payload'] = payload
json.dump(d, open(reg, 'w'))
PY

json_out="$WORK/json.out"
json_err="$WORK/json.err"
json_rc="$(run_merge "$json_registry" "$json_home" "$json_out" "$json_err")"
if [ "$json_rc" -eq 0 ] && [ -f "$json_target" ]; then
  assert_pass "json: missing file is created"
else
  assert_fail "json: missing file is created" "rc=$json_rc err=$(cat "$json_err")"
fi

if [ "$(json_get "$json_target" 'providers.litellm.baseUrl')" = '"http://127.0.0.1:4000/v1"' ]; then
  assert_pass "json: created file contains payload"
else
  assert_fail "json: created file contains payload" "$(cat "$json_target")"
fi

cp "$json_target" "$WORK/json.before"
json_rc="$(run_merge "$json_registry" "$json_home" "$json_out" "$json_err")"
if [ "$json_rc" -eq 0 ] && cmp -s "$WORK/json.before" "$json_target"; then
  assert_pass "json: second run is idempotent"
else
  assert_fail "json: second run is idempotent" "rc=$json_rc err=$(cat "$json_err")"
fi

project_python - "$json_target" <<'PY'
import json, sys
p = sys.argv[1]
d = json.load(open(p))
d['providers']['litellm']['models']['default']['maxInputTokens'] = 999
json.dump(d, open(p, 'w'), indent=2)
open(p, 'a').write('\n')
PY
json_rc="$(run_merge "$json_registry" "$json_home" "$json_out" "$json_err" --check)"
if [ "$json_rc" -ne 0 ] && grep -q "drift" "$json_out"; then
  assert_pass "json: --check detects one-token drift"
else
  assert_fail "json: --check detects one-token drift" "rc=$json_rc out=$(cat "$json_out") err=$(cat "$json_err")"
fi

cat >"$json_target" <<'JSON'
{
  "unrelated": {
    "keep": "yes",
    "list": [1, 2, 3]
  },
  "providers": {
    "other": {
      "untouched": true
    },
    "litellm": {
      "baseUrl": "http://old",
      "models": {}
    }
  },
  "tail": "keep-me"
}
JSON
json_rc="$(run_merge "$json_registry" "$json_home" "$json_out" "$json_err")"
if [ "$json_rc" -ne 0 ]; then
  assert_fail "json: merge with unrelated keys exits 0" "rc=$json_rc err=$(cat "$json_err")"
else
  assert_pass "json: merge with unrelated keys exits 0"
fi

if [ "$(json_get "$json_target" 'unrelated.keep')" = '"yes"' ] &&
  [ "$(json_get "$json_target" 'providers.other.untouched')" = 'true' ] &&
  [ "$(json_get "$json_target" 'tail')" = '"keep-me"' ]; then
  assert_pass "json: unrelated keys survive merge"
else
  assert_fail "json: unrelated keys survive merge" "$(cat "$json_target")"
fi

cat >"$json_target" <<'BAD'
{ "providers": { "litellm": [ }
BAD
cp "$json_target" "$WORK/json.corrupt.before"
json_rc="$(run_merge "$json_registry" "$json_home" "$json_out" "$json_err")"
if [ "$json_rc" -ne 0 ] && cmp -s "$WORK/json.corrupt.before" "$json_target"; then
  assert_pass "json: corrupt file errors and is not overwritten"
else
  assert_fail "json: corrupt file errors and is not overwritten" "rc=$json_rc changed=$(cmp -s "$WORK/json.corrupt.before" "$json_target" && echo no || echo yes) err=$(cat "$json_err")"
fi
if grep -Eq 'line|column|parse|invalid JSON' "$json_err"; then
  assert_pass "json: corrupt file error names parse position"
else
  assert_fail "json: corrupt file error names parse position" "$(cat "$json_err")"
fi

cat >"$json_target" <<'JSON'
{ "unrelated":   "keep-me",
  "nested": [1, 2, 3]
}
JSON
cp "$json_target" "$WORK/json.missing-slot.before"
json_rc="$(run_merge "$json_registry" "$json_home" "$json_out" "$json_err" --check)"
if [ "$json_rc" -ne 0 ] && grep -q "missing slot path" "$json_err"; then
  assert_pass "json: --check reports an absent dotted slot"
else
  assert_fail "json: --check reports an absent dotted slot" "rc=$json_rc err=$(cat "$json_err")"
fi

json_rc="$(run_merge "$json_registry" "$json_home" "$json_out" "$json_err")"
if [ "$json_rc" -eq 0 ] && [ "$(json_get "$json_target" 'providers.litellm.baseUrl')" = '"http://127.0.0.1:4000/v1"' ]; then
  assert_pass "json: absent dotted slot is inserted"
else
  assert_fail "json: absent dotted slot is inserted" "rc=$json_rc err=$(cat "$json_err") target=$(cat "$json_target")"
fi

if project_python - "$WORK/json.missing-slot.before" "$json_target" <<'PY'
import sys

before, after = (open(path, encoding='utf-8').read() for path in sys.argv[1:3])
assert after.startswith(before[0])
assert after.endswith(before[1:])
assert len(after) > len(before)
PY
then
  assert_pass "json: insertion preserves every byte outside the new slot"
else
  assert_fail "json: insertion preserves every byte outside the new slot" "target=$(cat "$json_target")"
fi

cp "$json_target" "$WORK/json.inserted.before"
json_rc="$(run_merge "$json_registry" "$json_home" "$json_out" "$json_err")"
if [ "$json_rc" -eq 0 ] && cmp -s "$WORK/json.inserted.before" "$json_target"; then
  assert_pass "json: inserted slot remerges without a rewrite"
else
  assert_fail "json: inserted slot remerges without a rewrite" "rc=$json_rc err=$(cat "$json_err")"
fi

json_rc="$(run_merge "$json_registry" "$json_home" "$json_out" "$json_err" --check)"
if [ "$json_rc" -eq 0 ]; then
  assert_pass "json: inserted slot passes --check"
else
  assert_fail "json: inserted slot passes --check" "rc=$json_rc out=$(cat "$json_out") err=$(cat "$json_err")"
fi

cat >"$json_target" <<'JSON'
{
  "providers": {
    "other": { "keep": true }
  },
  "tail": "keep-me"
}
JSON
cp "$json_target" "$WORK/json.missing-leaf.before"
json_rc="$(run_merge "$json_registry" "$json_home" "$json_out" "$json_err")"
if [ "$json_rc" -eq 0 ] &&
  [ "$(json_get "$json_target" 'providers.litellm.baseUrl')" = '"http://127.0.0.1:4000/v1"' ] &&
  [ "$(json_get "$json_target" 'providers.other.keep')" = 'true' ] &&
  [ "$(json_get "$json_target" 'tail')" = '"keep-me"' ]; then
  assert_pass "json: absent leaf key is inserted into an existing parent"
else
  assert_fail "json: absent leaf key is inserted into an existing parent" "rc=$json_rc err=$(cat "$json_err") target=$(cat "$json_target")"
fi

if project_python - "$WORK/json.missing-leaf.before" "$json_target" <<'PY'
import sys

before, after = (open(path, encoding='utf-8').read() for path in sys.argv[1:3])
cut = before.index('"providers": {') + len('"providers": {')
assert after[:cut] == before[:cut]
assert after.endswith(before[cut:])
PY
then
  assert_pass "json: leaf insertion preserves every byte outside the new slot"
else
  assert_fail "json: leaf insertion preserves every byte outside the new slot" "target=$(cat "$json_target")"
fi

# ---- JSONC format ----------------------------------------------------------

jsonc_home="$WORK/jsonc-home"
jsonc_registry="$WORK/jsonc-registry.json"
jsonc_payload="$WORK/jsonc-payload.json"
jsonc_target="$jsonc_home/.config/opencode/opencode.jsonc"
mkdir -p "$(dirname "$jsonc_target")"

cat >"$jsonc_payload" <<'JSON'
{
  "npm": "@ai-sdk/openai-compatible",
  "options": {
    "baseURL": "http://127.0.0.1:4000/v1"
  }
}
JSON

cat >"$jsonc_registry" <<'JSON'
{
  "version": 1,
  "harnesses": [
    {
      "harness": "jsonc-harness",
      "path": "~/.config/opencode/opencode.jsonc",
      "format": "jsonc",
      "slot": { "kind": "dotted-key", "path": "provider.litellm" },
      "payload": "IGNORED"
    }
  ]
}
JSON
project_python - "$jsonc_registry" "$jsonc_payload" <<'PY'
import json, sys
reg, payload = sys.argv[1], sys.argv[2]
d = json.load(open(reg))
d['harnesses'][0]['payload'] = payload
json.dump(d, open(reg, 'w'))
PY

cat >"$jsonc_target" <<'JSONC'
{
  // top comment should survive
  "provider": {
    "other": {
      "keep": true
    },
    "litellm": {
      // old value comment inside owned value may change; outside must survive
      "options": {
        "baseURL": "http://old"
      }
    }
  },
  // tail comment should survive
  "ui": {
    "theme": "dark"
  }
}
JSONC

jsonc_out="$WORK/jsonc.out"
jsonc_err="$WORK/jsonc.err"
jsonc_rc="$(run_merge "$jsonc_registry" "$jsonc_home" "$jsonc_out" "$jsonc_err")"
if [ "$jsonc_rc" -eq 0 ]; then
  assert_pass "jsonc: merge exits 0"
else
  assert_fail "jsonc: merge exits 0" "rc=$jsonc_rc err=$(cat "$jsonc_err")"
fi

if grep -q "// top comment should survive" "$jsonc_target" &&
  grep -q "// tail comment should survive" "$jsonc_target" &&
  grep -q '"theme": "dark"' "$jsonc_target"; then
  assert_pass "jsonc: comments and unrelated keys survive merge"
else
  assert_fail "jsonc: comments and unrelated keys survive merge" "$(cat "$jsonc_target")"
fi

if grep -q '"baseURL": "http://127.0.0.1:4000/v1"' "$jsonc_target"; then
  assert_pass "jsonc: owned slot value replaced"
else
  assert_fail "jsonc: owned slot value replaced" "$(cat "$jsonc_target")"
fi

cp "$jsonc_target" "$WORK/jsonc.before"
jsonc_rc="$(run_merge "$jsonc_registry" "$jsonc_home" "$jsonc_out" "$jsonc_err")"
if [ "$jsonc_rc" -eq 0 ] && cmp -s "$WORK/jsonc.before" "$jsonc_target"; then
  assert_pass "jsonc: second run is idempotent"
else
  assert_fail "jsonc: second run is idempotent" "rc=$jsonc_rc err=$(cat "$jsonc_err")"
fi

cat >"$jsonc_target" <<'JSONC'
{
  "provider": {
    "litellm": { broken
  }
}
JSONC
cp "$jsonc_target" "$WORK/jsonc.corrupt.before"
jsonc_rc="$(run_merge "$jsonc_registry" "$jsonc_home" "$jsonc_out" "$jsonc_err")"
if [ "$jsonc_rc" -ne 0 ] && cmp -s "$WORK/jsonc.corrupt.before" "$jsonc_target"; then
  assert_pass "jsonc: corrupt file errors and is not overwritten"
else
  assert_fail "jsonc: corrupt file errors and is not overwritten" "rc=$jsonc_rc changed=$(cmp -s "$WORK/jsonc.corrupt.before" "$jsonc_target" && echo no || echo yes) err=$(cat "$jsonc_err")"
fi

cat >"$jsonc_target" <<'JSONC'
{
  // trailing comma probe
  "provider": {
    "other": {
      "keep": true,
    },
    "litellm": {
      "options": {
        "baseURL": "http://old",
      }
    },
  },
  "plugins": [
    "first",
    "escaped \"comma,\" stays",
  ],
}
JSONC
cat >"$WORK/jsonc.trailing.expected" <<'JSONC'
{
  // trailing comma probe
  "provider": {
    "other": {
      "keep": true,
    },
    "litellm": {
      "npm": "@ai-sdk/openai-compatible",
      "options": {
        "baseURL": "http://127.0.0.1:4000/v1"
      }
    },
  },
  "plugins": [
    "first",
    "escaped \"comma,\" stays",
  ],
}
JSONC
jsonc_rc="$(run_merge "$jsonc_registry" "$jsonc_home" "$jsonc_out" "$jsonc_err")"
if [ "$jsonc_rc" -eq 0 ] && cmp -s "$WORK/jsonc.trailing.expected" "$jsonc_target"; then
  assert_pass "jsonc: trailing comma and escaped string survive outside owned slot"
else
  assert_fail "jsonc: trailing comma and escaped string survive outside owned slot" "rc=$jsonc_rc target=$(cat "$jsonc_target") err=$(cat "$jsonc_err")"
fi

cat >"$jsonc_target" <<'JSONC'
{
  "provider": {
    "litellm": {
      "options": {
        "baseURL": "http://old",,
      }
    }
  }
}
JSONC
cp "$jsonc_target" "$WORK/jsonc.double-comma.before"
jsonc_rc="$(run_merge "$jsonc_registry" "$jsonc_home" "$jsonc_out" "$jsonc_err")"
if [ "$jsonc_rc" -ne 0 ] && cmp -s "$WORK/jsonc.double-comma.before" "$jsonc_target"; then
  assert_pass "jsonc: double comma fails and leaves the source untouched"
else
  assert_fail "jsonc: double comma fails and leaves the source untouched" "rc=$jsonc_rc changed=$(cmp -s "$WORK/jsonc.double-comma.before" "$jsonc_target" && echo no || echo yes) err=$(cat "$jsonc_err")"
fi
if grep -Eq 'line|column|invalid JSON' "$jsonc_err"; then
  assert_pass "jsonc: double comma error names the parse failure"
else
  assert_fail "jsonc: double comma error names the parse failure" "$(cat "$jsonc_err")"
fi

cat >"$jsonc_target" <<'JSONC'
{
  // keep top comment
  "plugin": "keep", // keep inline comment
  "provider": {
    // keep inner comment
    "other": true,
  },
}
JSONC
jsonc_rc="$(run_merge "$jsonc_registry" "$jsonc_home" "$jsonc_out" "$jsonc_err")"
if [ "$jsonc_rc" -eq 0 ] &&
  grep -Fq '"baseURL": "http://127.0.0.1:4000/v1"' "$jsonc_target" &&
  grep -Fq '// keep top comment' "$jsonc_target" &&
  grep -Fq '"plugin": "keep", // keep inline comment' "$jsonc_target" &&
  grep -Fq '// keep inner comment' "$jsonc_target" &&
  grep -Fq '"other": true,' "$jsonc_target"; then
  assert_pass "jsonc: absent slot is inserted without touching comments or trailing commas"
else
  assert_fail "jsonc: absent slot is inserted without touching comments or trailing commas" "rc=$jsonc_rc err=$(cat "$jsonc_err") target=$(cat "$jsonc_target")"
fi

cp "$jsonc_target" "$WORK/jsonc.inserted.before"
jsonc_rc="$(run_merge "$jsonc_registry" "$jsonc_home" "$jsonc_out" "$jsonc_err")"
if [ "$jsonc_rc" -eq 0 ] && cmp -s "$WORK/jsonc.inserted.before" "$jsonc_target"; then
  assert_pass "jsonc: inserted slot remerges without a rewrite"
else
  assert_fail "jsonc: inserted slot remerges without a rewrite" "rc=$jsonc_rc err=$(cat "$jsonc_err")"
fi

jsonc_rc="$(run_merge "$jsonc_registry" "$jsonc_home" "$jsonc_out" "$jsonc_err" --check)"
if [ "$jsonc_rc" -eq 0 ]; then
  assert_pass "jsonc: inserted slot passes --check"
else
  assert_fail "jsonc: inserted slot passes --check" "rc=$jsonc_rc out=$(cat "$jsonc_out") err=$(cat "$jsonc_err")"
fi

# ---- YAML format -----------------------------------------------------------

yaml_home="$WORK/yaml-home"
yaml_registry="$WORK/yaml-registry.json"
yaml_payload="$WORK/yaml-payload.yaml"
yaml_target="$yaml_home/.hermes/config.yaml"
mkdir -p "$(dirname "$yaml_target")"

cat >"$yaml_payload" <<'YAML'
name: litellm
base_url: http://127.0.0.1:4000/v1
models:
  - default
  - default-free
YAML

cat >"$yaml_registry" <<'JSON'
{
  "version": 1,
  "harnesses": [
    {
      "harness": "yaml-harness",
      "path": "~/.hermes/config.yaml",
      "format": "yaml",
      "slot": {
        "kind": "yaml-named-item",
        "listKey": "custom_providers",
        "itemKey": "name",
        "itemName": "litellm"
      },
      "payload": "IGNORED"
    }
  ]
}
JSON
project_python - "$yaml_registry" "$yaml_payload" <<'PY'
import json, sys
reg, payload = sys.argv[1], sys.argv[2]
d = json.load(open(reg))
d['harnesses'][0]['payload'] = payload
json.dump(d, open(reg, 'w'))
PY

cat >"$yaml_target" <<'YAML'
# top-level comment
custom_providers:
  - name: other-provider
    base_url: https://example.invalid
    # keep this comment
  - name: litellm
    base_url: http://old
    models:
      - stale
other_key: keep-me
YAML

yaml_out="$WORK/yaml.out"
yaml_err="$WORK/yaml.err"
yaml_rc="$(run_merge "$yaml_registry" "$yaml_home" "$yaml_out" "$yaml_err")"
if [ "$yaml_rc" -eq 0 ]; then
  assert_pass "yaml: merge exits 0"
else
  assert_fail "yaml: merge exits 0" "rc=$yaml_rc err=$(cat "$yaml_err")"
fi

if grep -q "other-provider" "$yaml_target" &&
  grep -q "other_key: keep-me" "$yaml_target" &&
  grep -q "# keep this comment" "$yaml_target"; then
  assert_pass "yaml: unrelated list item, comment, and key survive merge"
else
  assert_fail "yaml: unrelated list item, comment, and key survive merge" "$(cat "$yaml_target")"
fi

if grep -q "base_url: http://127.0.0.1:4000/v1" "$yaml_target" &&
  grep -q "default-free" "$yaml_target"; then
  assert_pass "yaml: owned list item replaced"
else
  assert_fail "yaml: owned list item replaced" "$(cat "$yaml_target")"
fi

cp "$yaml_target" "$WORK/yaml.before"
yaml_rc="$(run_merge "$yaml_registry" "$yaml_home" "$yaml_out" "$yaml_err")"
if [ "$yaml_rc" -eq 0 ] && cmp -s "$WORK/yaml.before" "$yaml_target"; then
  assert_pass "yaml: second run is idempotent"
else
  assert_fail "yaml: second run is idempotent" "rc=$yaml_rc err=$(cat "$yaml_err")"
fi

project_python - "$yaml_target" <<'PY'
import sys
p = sys.argv[1]
text = open(p).read().replace('default-free', 'drifted')
open(p, 'w').write(text)
PY
yaml_rc="$(run_merge "$yaml_registry" "$yaml_home" "$yaml_out" "$yaml_err" --check)"
if [ "$yaml_rc" -ne 0 ] && grep -q "drift" "$yaml_out"; then
  assert_pass "yaml: --check detects one-token drift"
else
  assert_fail "yaml: --check detects one-token drift" "rc=$yaml_rc out=$(cat "$yaml_out") err=$(cat "$yaml_err")"
fi

cat >"$yaml_target" <<'YAML'
custom_providers:
  - name: litellm
    base_url: [unterminated
YAML
cp "$yaml_target" "$WORK/yaml.corrupt.before"
yaml_rc="$(run_merge "$yaml_registry" "$yaml_home" "$yaml_out" "$yaml_err")"
if [ "$yaml_rc" -ne 0 ] && cmp -s "$WORK/yaml.corrupt.before" "$yaml_target"; then
  assert_pass "yaml: corrupt file errors and is not overwritten"
else
  assert_fail "yaml: corrupt file errors and is not overwritten" "rc=$yaml_rc changed=$(cmp -s "$WORK/yaml.corrupt.before" "$yaml_target" && echo no || echo yes) err=$(cat "$yaml_err")"
fi

cat >"$yaml_target" <<'YAML'
# top-level comment
other_key: keep-me
YAML
cp "$yaml_target" "$WORK/yaml.no-list-key.before"
yaml_rc="$(run_merge "$yaml_registry" "$yaml_home" "$yaml_out" "$yaml_err" --check)"
if [ "$yaml_rc" -ne 0 ] && grep -q "missing YAML key" "$yaml_err"; then
  assert_pass "yaml: --check reports an absent list key"
else
  assert_fail "yaml: --check reports an absent list key" "rc=$yaml_rc err=$(cat "$yaml_err")"
fi

yaml_rc="$(run_merge "$yaml_registry" "$yaml_home" "$yaml_out" "$yaml_err")"
if [ "$yaml_rc" -eq 0 ] &&
  grep -Fq "# top-level comment" "$yaml_target" &&
  grep -Fq "other_key: keep-me" "$yaml_target" &&
  grep -Fq "base_url: http://127.0.0.1:4000/v1" "$yaml_target" &&
  grep -Fq "default-free" "$yaml_target"; then
  assert_pass "yaml: absent list key is appended"
else
  assert_fail "yaml: absent list key is appended" "rc=$yaml_rc err=$(cat "$yaml_err") target=$(cat "$yaml_target")"
fi

if project_python - "$WORK/yaml.no-list-key.before" "$yaml_target" <<'PY'
import sys

before, after = (open(path, encoding='utf-8').read() for path in sys.argv[1:3])
assert after.startswith(before)
assert len(after) > len(before)
PY
then
  assert_pass "yaml: append preserves every byte before the new list"
else
  assert_fail "yaml: append preserves every byte before the new list" "target=$(cat "$yaml_target")"
fi

cp "$yaml_target" "$WORK/yaml.appended.before"
yaml_rc="$(run_merge "$yaml_registry" "$yaml_home" "$yaml_out" "$yaml_err")"
if [ "$yaml_rc" -eq 0 ] && cmp -s "$WORK/yaml.appended.before" "$yaml_target"; then
  assert_pass "yaml: appended list remerges without a rewrite"
else
  assert_fail "yaml: appended list remerges without a rewrite" "rc=$yaml_rc err=$(cat "$yaml_err")"
fi

yaml_rc="$(run_merge "$yaml_registry" "$yaml_home" "$yaml_out" "$yaml_err" --check)"
if [ "$yaml_rc" -eq 0 ]; then
  assert_pass "yaml: appended list passes --check"
else
  assert_fail "yaml: appended list passes --check" "rc=$yaml_rc out=$(cat "$yaml_out") err=$(cat "$yaml_err")"
fi

# ---- TOML format -----------------------------------------------------------

toml_home="$WORK/toml-home"
toml_registry="$WORK/toml-registry.json"
toml_payload="$WORK/toml-payload.toml"
toml_target="$toml_home/.codex/config.toml"
mkdir -p "$(dirname "$toml_target")"

cat >"$toml_payload" <<'TOML'
model_provider = "litellm"

[model_providers.litellm]
name = "litellm"
base_url = "http://127.0.0.1:4000/v1"
wire_api = "responses"
TOML

cat >"$toml_registry" <<'JSON'
{
  "version": 1,
  "harnesses": [
    {
      "harness": "toml-harness",
      "path": "~/.codex/config.toml",
      "format": "toml",
      "slot": {
        "kind": "toml-provider-table",
        "topLevelKey": "model_provider",
        "table": "model_providers.litellm"
      },
      "payload": "IGNORED"
    }
  ]
}
JSON
project_python - "$toml_registry" "$toml_payload" <<'PY'
import json, sys
reg, payload = sys.argv[1], sys.argv[2]
d = json.load(open(reg))
d['harnesses'][0]['payload'] = payload
json.dump(d, open(reg, 'w'))
PY

cat >"$toml_target" <<'TOML'
# top comment
model = "old-model"
model_provider = "old-provider"

[profile.dev]
model = "keep-me"

[model_providers.litellm]
name = "litellm"
base_url = "http://old"
wire_api = "responses"

[other.section]
keep = true
TOML

toml_out="$WORK/toml.out"
toml_err="$WORK/toml.err"
toml_rc="$(run_merge "$toml_registry" "$toml_home" "$toml_out" "$toml_err")"
if [ "$toml_rc" -eq 0 ]; then
  assert_pass "toml: merge exits 0"
else
  assert_fail "toml: merge exits 0" "rc=$toml_rc err=$(cat "$toml_err")"
fi

if grep -q '# top comment' "$toml_target" &&
  grep -q '\[profile.dev\]' "$toml_target" &&
  grep -q 'model = "keep-me"' "$toml_target" &&
  grep -q '\[other.section\]' "$toml_target" &&
  grep -q 'keep = true' "$toml_target"; then
  assert_pass "toml: unrelated comments/sections survive merge"
else
  assert_fail "toml: unrelated comments/sections survive merge" "$(cat "$toml_target")"
fi

if grep -q 'model_provider = "litellm"' "$toml_target" &&
  grep -q 'base_url = "http://127.0.0.1:4000/v1"' "$toml_target"; then
  assert_pass "toml: owned key and table replaced"
else
  assert_fail "toml: owned key and table replaced" "$(cat "$toml_target")"
fi

cp "$toml_target" "$WORK/toml.before"
toml_rc="$(run_merge "$toml_registry" "$toml_home" "$toml_out" "$toml_err")"
if [ "$toml_rc" -eq 0 ] && cmp -s "$WORK/toml.before" "$toml_target"; then
  assert_pass "toml: second run is idempotent"
else
  assert_fail "toml: second run is idempotent" "rc=$toml_rc err=$(cat "$toml_err")"
fi

project_python - "$toml_target" <<'PY'
import sys
p = sys.argv[1]
text = open(p).read().replace('127.0.0.1:4000', '127.0.0.1:9999')
open(p, 'w').write(text)
PY
toml_rc="$(run_merge "$toml_registry" "$toml_home" "$toml_out" "$toml_err" --check)"
if [ "$toml_rc" -ne 0 ] && grep -q "drift" "$toml_out"; then
  assert_pass "toml: --check detects one-token drift"
else
  assert_fail "toml: --check detects one-token drift" "rc=$toml_rc out=$(cat "$toml_out") err=$(cat "$toml_err")"
fi

cat >"$toml_target" <<'TOML'
model_provider = "litellm"
[model_providers.litellm
name = "broken"
TOML
cp "$toml_target" "$WORK/toml.corrupt.before"
toml_rc="$(run_merge "$toml_registry" "$toml_home" "$toml_out" "$toml_err")"
if [ "$toml_rc" -ne 0 ] && cmp -s "$WORK/toml.corrupt.before" "$toml_target"; then
  assert_pass "toml: corrupt/unparseable file errors and is not overwritten"
else
  assert_fail "toml: corrupt/unparseable file errors and is not overwritten" "rc=$toml_rc changed=$(cmp -s "$WORK/toml.corrupt.before" "$toml_target" && echo no || echo yes) err=$(cat "$toml_err")"
fi

# ---- named-array-item (VS Code style) -------------------------------------

arr_home="$WORK/arr-home"
arr_registry="$WORK/arr-registry.json"
arr_payload="$WORK/arr-payload.json"
arr_target="$arr_home/.config/Code/User/chatLanguageModels.json"
mkdir -p "$(dirname "$arr_target")"

cat >"$arr_payload" <<'JSON'
{
  "name": "LiteLLM",
  "vendor": "litellm",
  "models": [
    { "id": "default" }
  ]
}
JSON

cat >"$arr_registry" <<JSON
{
  "\$schema": "../../src/modules/configs/harness-models.schema.json",
  "version": 1,
  "harnesses": [
    {
      "harness": "vscode",
      "path": "~/.config/Code/User/chatLanguageModels.json",
      "format": "json",
      "slot": {
        "kind": "named-array-item",
        "arrayPath": "\$",
        "matchKey": "name",
        "matchValue": "LiteLLM"
      },
      "payload": "$arr_payload"
    }
  ]
}
JSON

cat >"$arr_target" <<'JSON'
[
  {
    "name": "Other",
    "vendor": "other",
    "models": [
      { "id": "keep" }
    ]
  },
  {
    "name": "LiteLLM",
    "vendor": "old",
    "models": []
  }
]
JSON

arr_out="$WORK/arr.out"
arr_err="$WORK/arr.err"
arr_rc="$(run_merge "$arr_registry" "$arr_home" "$arr_out" "$arr_err")"
if [ "$arr_rc" -eq 0 ] && grep -q '"vendor": "other"' "$arr_target" && grep -q '"vendor": "litellm"' "$arr_target"; then
  assert_pass "json: named-array-item replaces owned item and keeps others"
else
  assert_fail "json: named-array-item replaces owned item and keeps others" "rc=$arr_rc err=$(cat "$arr_err") target=$(cat "$arr_target")"
fi

cp "$arr_target" "$WORK/arr.before"
arr_rc="$(run_merge "$arr_registry" "$arr_home" "$arr_out" "$arr_err")"
if [ "$arr_rc" -eq 0 ] && cmp -s "$WORK/arr.before" "$arr_target"; then
  assert_pass "json: named-array-item second run is idempotent"
else
  assert_fail "json: named-array-item second run is idempotent" "rc=$arr_rc err=$(cat "$arr_err")"
fi

project_python - "$arr_target" <<'PY'
import json, sys
p=sys.argv[1]
d=json.load(open(p))
for item in d:
  if item.get('name')=='LiteLLM':
    item['vendor']='drift'
json.dump(d, open(p,'w'), indent=2)
open(p,'a').write('\n')
PY
arr_rc="$(run_merge "$arr_registry" "$arr_home" "$arr_out" "$arr_err" --check)"
if [ "$arr_rc" -ne 0 ] && grep -q drift "$arr_out"; then
  assert_pass "json: named-array-item --check detects drift"
else
  assert_fail "json: named-array-item --check detects drift" "rc=$arr_rc out=$(cat "$arr_out") err=$(cat "$arr_err")"
fi

# ---- missing target file, both slot shapes ---------------------------------

json_new_home="$WORK/json-new-home"
json_new_target="$json_new_home/.config/harness/config.json"
json_new_absent=1
[ ! -e "$json_new_home" ] || json_new_absent=0
json_rc="$(run_merge "$json_registry" "$json_new_home" "$json_out" "$json_err")"
if [ "$json_new_absent" -eq 1 ] && [ "$json_rc" -eq 0 ] && [ -f "$json_new_target" ] &&
  project_python - "$json_new_target" <<'PY'
import json
import sys

data = json.load(open(sys.argv[1], encoding='utf-8'))
assert set(data) == {'providers'}
assert set(data['providers']) == {'litellm'}
assert data['providers']['litellm']['baseUrl'] == 'http://127.0.0.1:4000/v1'
PY
then
  assert_pass "dotted-key: missing target file is created with only the owned slot"
else
  assert_fail "dotted-key: missing target file is created with only the owned slot" "absent_before=$json_new_absent rc=$json_rc err=$(cat "$json_err")"
fi

yaml_new_home="$WORK/yaml-new-home"
yaml_new_target="$yaml_new_home/.hermes/config.yaml"
yaml_new_absent=1
[ ! -e "$yaml_new_home" ] || yaml_new_absent=0
yaml_rc="$(run_merge "$yaml_registry" "$yaml_new_home" "$yaml_out" "$yaml_err")"
if [ "$yaml_new_absent" -eq 1 ] && [ "$yaml_rc" -eq 0 ] && [ -f "$yaml_new_target" ] &&
  project_python - "$yaml_new_target" <<'PY'
import sys

import yaml

data = yaml.safe_load(open(sys.argv[1], encoding='utf-8'))
assert set(data) == {'custom_providers'}
assert [item['name'] for item in data['custom_providers']] == ['litellm']
assert data['custom_providers'][0]['base_url'] == 'http://127.0.0.1:4000/v1'
PY
then
  assert_pass "yaml-named-item: missing target file is created with only the owned slot"
else
  assert_fail "yaml-named-item: missing target file is created with only the owned slot" "absent_before=$yaml_new_absent rc=$yaml_rc err=$(cat "$yaml_err")"
fi

# ---- missing target created (YAML/TOML) ------------------------------------

yaml_missing_home="$WORK/yaml-missing-home"
yaml_missing_target="$yaml_missing_home/.hermes/config.yaml"
yaml_rc="$(run_merge "$yaml_registry" "$yaml_missing_home" "$yaml_out" "$yaml_err")"
if [ "$yaml_rc" -eq 0 ] && [ -f "$yaml_missing_target" ] && grep -q "default-free" "$yaml_missing_target"; then
  assert_pass "yaml: missing file is created"
else
  assert_fail "yaml: missing file is created" "rc=$yaml_rc err=$(cat "$yaml_err")"
fi

cp "$yaml_missing_target" "$WORK/yaml-created.before"
yaml_rc="$(run_merge "$yaml_registry" "$yaml_missing_home" "$yaml_out" "$yaml_err")"
if [ "$yaml_rc" -eq 0 ] && cmp -s "$WORK/yaml-created.before" "$yaml_missing_target"; then
  assert_pass "yaml: created file remerges without a rewrite"
else
  assert_fail "yaml: created file remerges without a rewrite" "rc=$yaml_rc changed=$(cmp -s "$WORK/yaml-created.before" "$yaml_missing_target" && echo no || echo yes) err=$(cat "$yaml_err")"
fi

yaml_rc="$(run_merge "$yaml_registry" "$yaml_missing_home" "$yaml_out" "$yaml_err" --check)"
if [ "$yaml_rc" -eq 0 ]; then
  assert_pass "yaml: created file passes --check"
else
  assert_fail "yaml: created file passes --check" "rc=$yaml_rc out=$(cat "$yaml_out") err=$(cat "$yaml_err")"
fi

toml_missing_home="$WORK/toml-missing-home"
toml_missing_target="$toml_missing_home/.codex/config.toml"
toml_rc="$(run_merge "$toml_registry" "$toml_missing_home" "$toml_out" "$toml_err")"
if [ "$toml_rc" -eq 0 ] && [ -f "$toml_missing_target" ] && grep -q 'model_provider = "litellm"' "$toml_missing_target"; then
  assert_pass "toml: missing file is created"
else
  assert_fail "toml: missing file is created" "rc=$toml_rc err=$(cat "$toml_err")"
fi

# ---- method-1 symlink write-through ----------------------------------------

link_home="$WORK/link-home"
link_source="$WORK/symlink-source.json"
link_target="$link_home/.config/harness/config.json"
mkdir -p "$(dirname "$link_target")"
link_out="$WORK/link.out"
link_err="$WORK/link.err"

link_rc="$(run_merge "$json_registry" "$link_home" "$link_out" "$link_err")"
if [ "$link_rc" -eq 0 ] && [ -f "$link_target" ]; then
  mv "$link_target" "$link_source"
  ln -s "$link_source" "$link_target"
  cp "$link_source" "$WORK/link-correct.before"
  link_rc="$(run_merge "$json_registry" "$link_home" "$link_out" "$link_err")"
  if [ "$link_rc" -eq 0 ] && [ -L "$link_target" ] && cmp -s "$WORK/link-correct.before" "$link_source"; then
    assert_pass "symlink: already-correct target is a no-op"
  else
    assert_fail "symlink: already-correct target is a no-op" "rc=$link_rc err=$(cat "$link_err")"
  fi
else
  assert_fail "symlink: fixture target could not be seeded" "rc=$link_rc err=$(cat "$link_err")"
fi

project_python - "$link_source" <<'PY'
import json, sys
p = sys.argv[1]
d = json.load(open(p, encoding='utf-8'))
d['providers']['litellm']['baseUrl'] = 'http://127.0.0.1:9999/v1'
json.dump(d, open(p, 'w', encoding='utf-8'), indent=2)
open(p, 'a', encoding='utf-8').write('\n')
PY
cp "$link_source" "$WORK/link-drift.before"
link_rc="$(run_merge "$json_registry" "$link_home" "$link_out" "$link_err")"
if [ "$link_rc" -ne 0 ] && grep -Fq 'refusing to write through managed symlink' "$link_err" && grep -Fq '.config/harness/config.json' "$link_err" && grep -Fq 'update the tracked source' "$link_err" && cmp -s "$WORK/link-drift.before" "$link_source"; then
  assert_pass "symlink: write mode refuses drift and leaves the source untouched"
else
  assert_fail "symlink: write mode refuses drift and leaves the source untouched" "rc=$link_rc err=$(cat "$link_err")"
fi

link_rc="$(run_merge "$json_registry" "$link_home" "$link_out" "$link_err" --check)"
if [ "$link_rc" -ne 0 ] && grep -q 'slot drift' "$link_out" && cmp -s "$WORK/link-drift.before" "$link_source"; then
  assert_pass "symlink: --check still reports drift"
else
  assert_fail "symlink: --check still reports drift" "rc=$link_rc out=$(cat "$link_out") err=$(cat "$link_err")"
fi

# ---- TOML notify slot (Codex notify adapter) ------------------------------

notify_home="$WORK/toml-notify-home"
notify_registry="$WORK/toml-notify-registry.json"
notify_payload="$WORK/toml-notify-payload.toml"
notify_target="$notify_home/.codex/config.toml"
mkdir -p "$(dirname "$notify_target")"

cat >"$notify_payload" <<'TOML'
notify = ["nucleus-utils", "harness", "send-notification", "codex", "needs-input"]
TOML

cat >"$notify_registry" <<'JSON'
{
  "version": 1,
  "harnesses": [
    {
      "harness": "toml-notify-harness",
      "path": "~/.codex/config.toml",
      "format": "toml",
      "slot": { "kind": "toml-notify", "key": "notify" },
      "payload": "IGNORED"
    }
  ]
}
JSON
project_python - "$notify_registry" "$notify_payload" <<'PY'
import json, sys
reg, payload = sys.argv[1], sys.argv[2]
d = json.load(open(reg))
d['harnesses'][0]['payload'] = payload
json.dump(d, open(reg, 'w'))
PY

cat >"$notify_target" <<'TOML'
# top comment
model_provider = "litellm"

[profile.dev]
model = "keep-me"

[model_providers.litellm]
name = "litellm"
base_url = "http://127.0.0.1:4000/v1"

[other.section]
keep = true
TOML

notify_out="$WORK/toml-notify.out"
notify_err="$WORK/toml-notify.err"
notify_rc="$(run_merge "$notify_registry" "$notify_home" "$notify_out" "$notify_err")"
if [ "$notify_rc" -eq 0 ]; then
  assert_pass "toml-notify: merge exits 0"
else
  assert_fail "toml-notify: merge exits 0" "rc=$notify_rc err=$(cat "$notify_err")"
fi

if grep -Fq 'notify = ["nucleus-utils", "harness", "send-notification", "codex", "needs-input"]' "$notify_target"; then
  assert_pass "toml-notify: owned notify key is replaced"
else
  assert_fail "toml-notify: owned notify key is replaced" "$(cat "$notify_target")"
fi

if grep -q '# top comment' "$notify_target" &&
  grep -q 'model_provider = "litellm"' "$notify_target" &&
  grep -q '\[profile.dev\]' "$notify_target" &&
  grep -q 'model = "keep-me"' "$notify_target" &&
  grep -q 'base_url = "http://127.0.0.1:4000/v1"' "$notify_target" &&
  grep -q '\[other.section\]' "$notify_target" &&
  grep -q 'keep = true' "$notify_target"; then
  assert_pass "toml-notify: unrelated comments, keys and tables survive merge"
else
  assert_fail "toml-notify: unrelated comments, keys and tables survive merge" "$(cat "$notify_target")"
fi

cp "$notify_target" "$WORK/toml-notify.before"
notify_rc="$(run_merge "$notify_registry" "$notify_home" "$notify_out" "$notify_err")"
if [ "$notify_rc" -eq 0 ] && cmp -s "$WORK/toml-notify.before" "$notify_target"; then
  assert_pass "toml-notify: second run is idempotent"
else
  assert_fail "toml-notify: second run is idempotent" "rc=$notify_rc err=$(cat "$notify_err")"
fi

project_python - "$notify_target" <<'PY'
import sys
p = sys.argv[1]
text = open(p).read().replace('"needs-input"', '"approval"')
open(p, 'w').write(text)
PY
notify_rc="$(run_merge "$notify_registry" "$notify_home" "$notify_out" "$notify_err" --check)"
if [ "$notify_rc" -ne 0 ] && grep -q 'drift' "$notify_out"; then
  assert_pass "toml-notify: --check detects one-token drift"
else
  assert_fail "toml-notify: --check detects one-token drift" "rc=$notify_rc out=$(cat "$notify_out") err=$(cat "$notify_err")"
fi

notify_missing_home="$WORK/toml-notify-missing-home"
notify_rc="$(run_merge "$notify_registry" "$notify_missing_home" "$notify_out" "$notify_err")"
if [ "$notify_rc" -eq 0 ] && grep -Fq 'notify = ["nucleus-utils", "harness", "send-notification", "codex", "needs-input"]' "$notify_missing_home/.codex/config.toml"; then
  assert_pass "toml-notify: missing file is created with only the owned key"
else
  assert_fail "toml-notify: missing file is created with only the owned key" "rc=$notify_rc err=$(cat "$notify_err")"
fi

cat >"$notify_target" <<'TOML'
notify = ["nucleus-utils"
TOML
cp "$notify_target" "$WORK/toml-notify.corrupt.before"
notify_rc="$(run_merge "$notify_registry" "$notify_home" "$notify_out" "$notify_err")"
if [ "$notify_rc" -ne 0 ] && cmp -s "$WORK/toml-notify.corrupt.before" "$notify_target"; then
  assert_pass "toml-notify: corrupt file errors and is not overwritten"
else
  assert_fail "toml-notify: corrupt file errors and is not overwritten" "rc=$notify_rc changed=$(cmp -s "$WORK/toml-notify.corrupt.before" "$notify_target" && echo no || echo yes) err=$(cat "$notify_err")"
fi

# ---- LiteLLM master key placeholder substitution --------------------------

placeholder_home="$WORK/placeholder-home"
placeholder_registry="$WORK/placeholder-registry.json"
placeholder_payload="$WORK/placeholder-payload.json"
placeholder_target="$placeholder_home/.config/harness/placeholder.json"
placeholder_key="$WORK/litellm-master-key"
mkdir -p "$(dirname "$placeholder_target")"
printf 'test-litellm-master-key\n' >"$placeholder_key"

cat >"$placeholder_payload" <<'JSON'
{
  "apiKey": "__NUCLEUS_LITELLM_MASTER_KEY__",
  "baseURL": "http://127.0.0.1:4000/v1"
}
JSON

cat >"$placeholder_registry" <<JSON
{
  "harnesses": [
    {
      "harness": "placeholder-test",
      "path": "~/.config/harness/placeholder.json",
      "format": "json",
      "slot": { "kind": "dotted-key", "path": "providers.litellm" },
      "payload": "$placeholder_payload"
    }
  ]
}
JSON

cat >"$placeholder_target" <<'JSON'
{"providers":{}}
JSON

placeholder_out="$WORK/placeholder.out"
placeholder_err="$WORK/placeholder.err"
placeholder_rc="$(run_merge "$placeholder_registry" "$placeholder_home" "$placeholder_out" "$placeholder_err" --litellm-master-key-file "$placeholder_key")"
if [ "$placeholder_rc" -eq 0 ]; then
  assert_pass "placeholder: merge exits 0 with master key file"
else
  assert_fail "placeholder: merge exits 0 with master key file" "rc=$placeholder_rc err=$(cat "$placeholder_err")"
fi

if project_python - "$placeholder_target" <<'PY'
import json, sys
d = json.load(open(sys.argv[1]))
v = d.get('providers', {}).get('litellm', {}).get('apiKey')
sys.exit(0 if v == 'test-litellm-master-key' else 1)
PY
then
  assert_pass "placeholder: resolved slot contains substituted key"
else
  assert_fail "placeholder: resolved slot contains substituted key" "$(cat "$placeholder_target")"
fi

if grep -q '__NUCLEUS_LITELLM_MASTER_KEY__' "$placeholder_target"; then
  assert_fail "placeholder: resolved slot never contains placeholder" "$(cat "$placeholder_target")"
else
  assert_pass "placeholder: resolved slot never contains placeholder"
fi

# --check resolves placeholder before comparing.
placeholder_rc="$(run_merge "$placeholder_registry" "$placeholder_home" "$placeholder_out" "$placeholder_err" --check --litellm-master-key-file "$placeholder_key")"
if [ "$placeholder_rc" -eq 0 ]; then
  assert_pass "placeholder: --check passes with substituted key"
else
  assert_fail "placeholder: --check passes with substituted key" "rc=$placeholder_rc out=$(cat "$placeholder_out") err=$(cat "$placeholder_err")"
fi

# Missing keyfile arg with placeholder is a hard error.
placeholder_rc="$(run_merge "$placeholder_registry" "$placeholder_home" "$placeholder_out" "$placeholder_err")"
if [ "$placeholder_rc" -ne 0 ] && grep -q 'no --litellm-master-key-file was provided' "$placeholder_err"; then
  assert_pass "placeholder: missing keyfile arg is a hard error"
else
  assert_fail "placeholder: missing keyfile arg is a hard error" "rc=$placeholder_rc err=$(cat "$placeholder_err")"
fi

# Missing keyfile path is a hard error naming the path.
placeholder_rc="$(run_merge "$placeholder_registry" "$placeholder_home" "$placeholder_out" "$placeholder_err" --litellm-master-key-file "$WORK/no-such-key")"
if [ "$placeholder_rc" -ne 0 ] && grep -q 'litellm master key file not found' "$placeholder_err" && grep -q "$WORK/no-such-key" "$placeholder_err"; then
  assert_pass "placeholder: missing keyfile is a hard error naming the path"
else
  assert_fail "placeholder: missing keyfile is a hard error naming the path" "rc=$placeholder_rc err=$(cat "$placeholder_err")"
fi

# ---- Pi env interpolation (no literal substitution) ----------------------

pi_home="$WORK/pi-home"
pi_registry="$WORK/pi-registry.json"
pi_payload="$WORK/pi-payload.json"
pi_target="$pi_home/.pi/agent/models.json"
pi_key="$WORK/pi-master-key"
mkdir -p "$(dirname "$pi_target")"
printf 'test-litellm-master-key\n' >"$pi_key"

cat >"$pi_payload" <<'JSON'
{
  "apiKey": "${LITELLM_MASTER_KEY}",
  "baseUrl": "http://127.0.0.1:4000/v1",
  "models": [
    {"id": "default"}
  ]
}
JSON

cat >"$pi_registry" <<JSON
{
  "harnesses": [
    {
      "harness": "pi",
      "path": "~/.pi/agent/models.json",
      "format": "json",
      "slot": { "kind": "dotted-key", "path": "providers.litellm" },
      "payload": "$pi_payload"
    }
  ]
}
JSON

cat >"$pi_target" <<'JSON'
{"providers":{}}
JSON

pi_out="$WORK/pi.out"
pi_err="$WORK/pi.err"
pi_rc="$(run_merge "$pi_registry" "$pi_home" "$pi_out" "$pi_err")"
if [ "$pi_rc" -eq 0 ]; then
  assert_pass "pi: merge exits 0 without key file"
else
  assert_fail "pi: merge exits 0 without key file" "rc=$pi_rc err=$(cat "$pi_err")"
fi

if project_python - "$pi_target" <<'PY'
import json, sys
d = json.load(open(sys.argv[1]))
v = d.get('providers', {}).get('litellm', {}).get('apiKey')
sys.exit(0 if v == '${LITELLM_MASTER_KEY}' else 1)
PY
then
  assert_pass "pi: merged slot contains \${LITELLM_MASTER_KEY}"
else
  assert_fail "pi: merged slot contains \${LITELLM_MASTER_KEY}" "$(cat "$pi_target")"
fi

if grep -q 'sk-' "$pi_target"; then
  assert_fail "pi: merged slot contains no literal sk- value" "$(cat "$pi_target")"
else
  assert_pass "pi: merged slot contains no literal sk- value"
fi

# With key file provided, substitution is still a no-op for pi (no placeholder).
pi_rc="$(run_merge "$pi_registry" "$pi_home" "$pi_out" "$pi_err" --litellm-master-key-file "$pi_key")"
if [ "$pi_rc" -eq 0 ] && project_python - "$pi_target" <<'PY'
import json, sys
d = json.load(open(sys.argv[1]))
v = d.get('providers', {}).get('litellm', {}).get('apiKey')
sys.exit(0 if v == '${LITELLM_MASTER_KEY}' else 1)
PY
then
  assert_pass "pi: merge with key file still leaves \${LITELLM_MASTER_KEY}"
else
  assert_fail "pi: merge with key file still leaves \${LITELLM_MASTER_KEY}" "rc=$pi_rc target=$(cat "$pi_target") err=$(cat "$pi_err")"
fi

finish_tests
