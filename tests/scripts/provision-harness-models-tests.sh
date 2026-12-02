#!/usr/bin/env bash
# Tests for the POSIX provisionHarnessModels activation entrypoint.
# Task B5: harness selection, host-split paths, and hard errors.
set -euo pipefail

SCRIPT_DIR="$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd -P)"
REPO_ROOT="$(CDPATH='' cd -- "$SCRIPT_DIR/../.." && pwd -P)"
# shellcheck source=./test-lib.sh
. "$SCRIPT_DIR/test-lib.sh"

require_command python3 "the merge tool is a Python script"
require_command jq "the activation entrypoint reads the registry with jq"

ENTRYPOINT="$REPO_ROOT/src/scripts/agents/provision-harness-models.sh"
MERGE_TOOL="$REPO_ROOT/src/scripts/agents/merge-harness-models.py"
REGISTRY="$REPO_ROOT/src/modules/configs/harness-models.json"
HOST_KEY='NixOS'
PYTHON_BIN="$(command -v python3)"
JQ_BIN="$(command -v jq)"

WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

HOME_DIR="$WORK/home"
EMPTY_HOME="$WORK/empty-home"
mkdir -p "$HOME_DIR/.pi/agent" "$HOME_DIR/.config/opencode" "$HOME_DIR/.claude" "$HOME_DIR/.config/Code/User" "$EMPTY_HOME"
MASTER_KEY_FILE="$WORK/litellm-master-key"
printf 'test-litellm-master-key\n' >"$MASTER_KEY_FILE"

OUT="$WORK/out"
ERR="$WORK/err"

if "$ENTRYPOINT" "$PYTHON_BIN" "$JQ_BIN" "$REPO_ROOT" "$REGISTRY" "$HOST_KEY" "$HOME_DIR" "$MASTER_KEY_FILE" >"$OUT" 2>"$ERR"; then
  assert_pass 'entrypoint merges installed harnesses'
else
  assert_fail 'entrypoint merges installed harnesses' "rc=$? out=$(cat "$OUT") err=$(cat "$ERR")"
fi

for target in \
  "$HOME_DIR/.pi/agent/models.json" \
  "$HOME_DIR/.config/opencode/opencode.jsonc" \
  "$HOME_DIR/.claude/settings.json" \
  "$HOME_DIR/.config/Code/User/chatLanguageModels.json"; do
  if [ -f "$target" ]; then
    assert_pass "created $target"
  else
    assert_fail "created $target" 'target is absent'
  fi
done

for created in "$HOME_DIR/.copilot" "$HOME_DIR/.codex"; do
  if [ -d "$created" ]; then
    assert_pass "created config directory $created"
  else
    assert_fail "created config directory $created" 'directory is absent'
  fi
done

for absent in "$HOME_DIR/.hermes" "$HOME_DIR/Library" "$HOME_DIR/AppData"; do
  if [ -e "$absent" ]; then
    assert_fail "no directory for unregistered harness at $absent" 'path was created'
  else
    assert_pass "no directory for unregistered harness at $absent"
  fi
done

if grep -q 'no config directory' "$OUT"; then
  assert_fail 'no harness is skipped for a missing directory' "out=$(cat "$OUT")"
else
  assert_pass 'no harness is skipped for a missing directory'
fi

CODEX_HOME="$WORK/codex-home"
mkdir -p "$CODEX_HOME/.codex"
: >"$CODEX_HOME/.codex/config.toml"

if "$ENTRYPOINT" "$PYTHON_BIN" "$JQ_BIN" "$REPO_ROOT" "$REGISTRY" "$HOST_KEY" "$CODEX_HOME" "$MASTER_KEY_FILE" >"$OUT" 2>"$ERR"; then
  if grep -q "skipped codex: no config directory" "$OUT"; then
    assert_fail 'config-only codex is merged without an install' "out=$(cat "$OUT")"
  elif grep -q 'model_provider = "litellm"' "$CODEX_HOME/.codex/config.toml" &&
    grep -q 'base_url = "http://127.0.0.1:4000/v1"' "$CODEX_HOME/.codex/config.toml"; then
    assert_pass 'config-only codex is merged without an install'
  else
    assert_fail 'config-only codex is merged without an install' 'the Codex payload was not merged'
  fi
else
  assert_fail 'config-only codex is merged without an install' "rc=$? out=$(cat "$OUT") err=$(cat "$ERR")"
fi

if "$PYTHON_BIN" - "$HOME_DIR" <<'PY'
import json
import sys
from pathlib import Path

home = Path(sys.argv[1])
pi = json.loads((home / '.pi/agent/models.json').read_text())
assert 'litellm' in pi['providers']
claude = json.loads((home / '.claude/settings.json').read_text())
assert claude['env']['ANTHROPIC_MODEL'] == 'default'
vscode = json.loads((home / '.config/Code/User/chatLanguageModels.json').read_text())
assert [item['name'] for item in vscode] == ['LiteLLM']
PY
then
  assert_pass 'merged slots carry the registry payloads'
else
  assert_fail 'merged slots carry the registry payloads' 'a target slot did not match its payload'
fi

cp "$HOME_DIR/.pi/agent/models.json" "$WORK/models.snapshot"
if "$ENTRYPOINT" "$PYTHON_BIN" "$JQ_BIN" "$REPO_ROOT" "$REGISTRY" "$HOST_KEY" "$HOME_DIR" "$MASTER_KEY_FILE" >"$OUT" 2>"$ERR"; then
  if cmp -s "$WORK/models.snapshot" "$HOME_DIR/.pi/agent/models.json"; then
    assert_pass 'repeated activation is idempotent'
  else
    assert_fail 'repeated activation is idempotent' 'target changed on the second run'
  fi
else
  assert_fail 'repeated activation is idempotent' "rc=$? out=$(cat "$OUT") err=$(cat "$ERR")"
fi

if "$PYTHON_BIN" "$MERGE_TOOL" --check --repo-root "$REPO_ROOT" --home "$HOME_DIR" --host "$HOST_KEY" \
  --litellm-master-key-file "$MASTER_KEY_FILE" \
  --harness pi --harness opencode --harness claude --harness vscode >"$OUT" 2>"$ERR"; then
  assert_pass 'merge --check passes for the installed harnesses'
else
  assert_fail 'merge --check passes for the installed harnesses' "out=$(cat "$OUT") err=$(cat "$ERR")"
fi

if "$ENTRYPOINT" "$WORK/no-python" "$JQ_BIN" "$REPO_ROOT" "$REGISTRY" "$HOST_KEY" "$HOME_DIR" "$MASTER_KEY_FILE" >"$OUT" 2>"$ERR"; then
  assert_fail 'missing python is a hard error' "rc=0 out=$(cat "$OUT")"
elif grep -q 'python interpreter not found' "$ERR"; then
  assert_pass 'missing python is a hard error'
else
  assert_fail 'missing python is a hard error' "err=$(cat "$ERR")"
fi

if "$ENTRYPOINT" "$PYTHON_BIN" "$JQ_BIN" "$REPO_ROOT" "$WORK/no-registry.json" "$HOST_KEY" "$HOME_DIR" "$MASTER_KEY_FILE" >"$OUT" 2>"$ERR"; then
  assert_fail 'missing registry is a hard error' "rc=0 out=$(cat "$OUT")"
elif grep -q 'registry not found' "$ERR"; then
  assert_pass 'missing registry is a hard error'
else
  assert_fail 'missing registry is a hard error' "err=$(cat "$ERR")"
fi

if "$ENTRYPOINT" "$PYTHON_BIN" "$JQ_BIN" "$REPO_ROOT" "$REGISTRY" "$HOST_KEY" "$EMPTY_HOME" "$MASTER_KEY_FILE" >"$OUT" 2>"$ERR"; then
  missing=()
  for target in \
    "$EMPTY_HOME/.pi/agent/models.json" \
    "$EMPTY_HOME/.config/opencode/opencode.jsonc" \
    "$EMPTY_HOME/.claude/settings.json" \
    "$EMPTY_HOME/.config/Code/User/chatLanguageModels.json" \
    "$EMPTY_HOME/.copilot/providers.json" \
    "$EMPTY_HOME/.codex/config.toml"; do
    if [ ! -f "$target" ]; then
      missing+=("$target")
    fi
  done
  if [ "${#missing[@]}" -eq 0 ] && ! grep -q 'no config directory' "$OUT"; then
    assert_pass 'every registered config is created in an empty home'
  else
    assert_fail 'every registered config is created in an empty home' "missing=${missing[*]} out=$(cat "$OUT") err=$(cat "$ERR")"
  fi
else
  assert_fail 'every registered config is created in an empty home' "rc=$? out=$(cat "$OUT") err=$(cat "$ERR")"
fi

finish_tests
