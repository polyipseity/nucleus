#!/usr/bin/env bash
# Focused tests for the writing-lint skeleton: CLI help, config migration, corpus probe,
# and the promise that uv leaves no dependency artifacts in the skill tree.

set -uo pipefail

SCRIPT_DIR="$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd -P)"
# shellcheck source=test-lib.sh
. "$SCRIPT_DIR/test-lib.sh"

REPO_ROOT="${NUCLEUS_REPO_ROOT:-$(CDPATH='' cd -- "$SCRIPT_DIR/../.." && pwd -P)}"
readonly REPO_ROOT
SKILL_DIR="$REPO_ROOT/src/users/default/agents/skills/writing-lint"
readonly SKILL_DIR
MAIN_PY="$SKILL_DIR/main.py"
readonly MAIN_PY

require_command uv "writing-lint is a PEP 723 script run through uv"
require_command python3 "config fixtures and results are JSON"

# Pin uv's cache before redirecting HOME for the corpus probes. uv resolves the
# script's pinned dependencies from this cache, and --offline forbids a fetch.
UV_CACHE_DIR="$(uv cache dir)"
export UV_CACHE_DIR

TMP_ROOT="$(mktemp -d)"
export TMP_ROOT

_run_main() { # <stdout-file> <stderr-file> <args...>
  local out="$1" err="$2"
  shift 2
  (cd "$REPO_ROOT" && uv run --offline --script "$MAIN_PY" "$@") >"$out" 2>"$err"
}

_run_main_isolated() { # <home> <nltk-data> <stdout-file> <stderr-file> <args...>
  local home="$1" data="$2" out="$3" err="$4"
  shift 4
  (cd "$REPO_ROOT" && HOME="$home" NLTK_DATA="$data" uv run --offline --script "$MAIN_PY" "$@") >"$out" 2>"$err"
}

_t_help_lists_every_mode_and_the_suppression_marker() {
  local out="$TMP_ROOT/help.out" err="$TMP_ROOT/help.err" text rc=0
  _run_main "$out" "$err" --help || rc=$?
  text="$(cat "$out")"
  if [ "$rc" -eq 0 ] && [[ "$text" == *"files"* ]] && [[ "$text" == *"stdin"* ]] &&
    [[ "$text" == *"sweep"* ]] && [[ "$text" == *"diff"* ]] &&
    [[ "$text" == *"autofix"* ]] && [[ "$text" == *"migrate-config"* ]] &&
    [[ "$text" == *"agents-skill-writing-lint:"* ]]; then
    assert_pass "offline --help lists all six modes and the suppression marker"
  else
    assert_fail "offline --help lists all six modes and the suppression marker" \
      "rc=$rc stdout=[$text] stderr=[$(cat "$err")]"
  fi
}

_t_versionless_config_migrates_to_version_one() {
  local cfg="$TMP_ROOT/v0.json" original="$TMP_ROOT/v0-original.json"
  local out="$TMP_ROOT/v0.out" err="$TMP_ROOT/v0.err" rc=0
  local expected='{
  "profile": "technical-docs",
  "version": 1
}'
  printf '%s\n' '{"profile": "technical-docs"}' >"$cfg"
  cp "$cfg" "$original"
  _run_main "$out" "$err" --mode migrate-config --config "$cfg" || rc=$?
  if [ "$rc" -eq 0 ] && [ "$(cat "$out")" = "$expected" ] && cmp -s "$cfg" "$original"; then
    assert_pass "a versionless config migrates to version 1 on stdout without rewriting the source"
  else
    assert_fail "a versionless config migrates to version 1 on stdout without rewriting the source" \
      "rc=$rc stdout=[$(cat "$out")] stderr=[$(cat "$err")] source_unchanged=$(cmp -s "$cfg" "$original" && printf yes || printf no)"
  fi
}

_t_version_zero_config_migrates_to_version_one() {
  local cfg="$TMP_ROOT/v0-explicit.json" out="$TMP_ROOT/v0-explicit.out"
  local err="$TMP_ROOT/v0-explicit.err" rc=0
  printf '%s\n' '{"version": 0, "profile": "general"}' >"$cfg"
  _run_main "$out" "$err" --mode migrate-config --config "$cfg" || rc=$?
  if [ "$rc" -eq 0 ] && [ "$(cat "$out")" = '{
  "profile": "general",
  "version": 1
}' ]; then
    assert_pass "an explicit version 0 config migrates to version 1"
  else
    assert_fail "an explicit version 0 config migrates to version 1" \
      "rc=$rc stdout=[$(cat "$out")] stderr=[$(cat "$err")]"
  fi
}

_t_current_config_is_unchanged() {
  local cfg="$TMP_ROOT/v1.json" out="$TMP_ROOT/v1.out" err="$TMP_ROOT/v1.err" rc=0
  printf '%s\n' '{"version": 1, "profile": "commit-message"}' >"$cfg"
  _run_main "$out" "$err" --mode migrate-config --config "$cfg" || rc=$?
  if [ "$rc" -eq 0 ] && [ "$(cat "$out")" = '{
  "profile": "commit-message",
  "version": 1
}' ]; then
    assert_pass "a current config passes through unchanged"
  else
    assert_fail "a current config passes through unchanged" \
      "rc=$rc stdout=[$(cat "$out")] stderr=[$(cat "$err")]"
  fi
}

_t_unknown_config_key_is_rejected() {
  local cfg="$TMP_ROOT/unknown.json" out="$TMP_ROOT/unknown.out"
  local err="$TMP_ROOT/unknown.err" text rc=0
  printf '%s\n' '{"profile": "general", "bogus": true}' >"$cfg"
  _run_main "$out" "$err" --mode migrate-config --config "$cfg" || rc=$?
  text="$(cat "$err")"
  if [ "$rc" -ne 0 ] && [[ "$text" == *bogus* ]]; then
    assert_pass "an unknown config key is rejected and named in the error"
  else
    assert_fail "an unknown config key is rejected and named in the error" \
      "rc=$rc stdout=[$(cat "$out")] stderr=[$text]"
  fi
}

_t_boolean_version_is_rejected() {
  local cfg="$TMP_ROOT/boolean-version.json" out="$TMP_ROOT/boolean-version.out"
  local err="$TMP_ROOT/boolean-version.err" text rc=0
  printf '%s\n' '{"version": false}' >"$cfg"
  _run_main "$out" "$err" --mode migrate-config --config "$cfg" || rc=$?
  text="$(cat "$err")"
  if [ "$rc" -ne 0 ] && [[ "$text" == *version* ]]; then
    assert_pass "a boolean version is rejected instead of treated as version 0"
  else
    assert_fail "a boolean version is rejected instead of treated as version 0" \
      "rc=$rc stdout=[$(cat "$out")] stderr=[$text]"
  fi
}

_t_missing_corpus_error_names_nltk_data() {
  local home="$TMP_ROOT/empty-home" data="$TMP_ROOT/empty-nltk"
  local out="$TMP_ROOT/corpus-missing.out" err="$TMP_ROOT/corpus-missing.err"
  local text rc=0
  mkdir -p "$home" "$data"
  _run_main_isolated "$home" "$data" "$out" "$err" --check-corpus || rc=$?
  text="$(cat "$err")"
  if [ "$rc" -ne 0 ] && [[ "$text" == *NLTK_DATA* ]]; then
    assert_pass "a missing cmudict corpus fails fast with an error naming NLTK_DATA"
  else
    assert_fail "a missing cmudict corpus fails fast with an error naming NLTK_DATA" \
      "rc=$rc stdout=[$(cat "$out")] stderr=[$text]"
  fi
}

_t_present_corpus_probe_succeeds() {
  local home="$TMP_ROOT/probe-home" data="$TMP_ROOT/probe-nltk"
  local out="$TMP_ROOT/corpus-present.out" err="$TMP_ROOT/corpus-present.err" rc=0
  mkdir -p "$home" "$data/corpora/cmudict"
  _run_main_isolated "$home" "$data" "$out" "$err" --check-corpus || rc=$?
  if [ "$rc" -eq 0 ]; then
    assert_pass "a corpus under NLTK_DATA satisfies the probe"
  else
    assert_fail "a corpus under NLTK_DATA satisfies the probe" \
      "rc=$rc stdout=[$(cat "$out")] stderr=[$(cat "$err")]"
  fi
}

_t_uv_leaves_no_dependency_artifacts_in_the_skill_tree() {
  local artifacts
  artifacts="$(find "$SKILL_DIR" -mindepth 1 \( -name '.venv' -o -name 'uv.lock' -o -name '__pycache__' \) -print)"
  if [ -z "$artifacts" ]; then
    assert_pass "uv leaves no .venv, uv.lock, or __pycache__ in the skill tree"
  else
    assert_fail "uv leaves no .venv, uv.lock, or __pycache__ in the skill tree" "$artifacts"
  fi
}

section 1 "writing-lint skeleton"
_t_help_lists_every_mode_and_the_suppression_marker
section 2 "config migration"
_t_versionless_config_migrates_to_version_one
_t_version_zero_config_migrates_to_version_one
_t_current_config_is_unchanged
_t_unknown_config_key_is_rejected
_t_boolean_version_is_rejected
section 3 "corpus probe"
_t_missing_corpus_error_names_nltk_data
_t_present_corpus_probe_succeeds
section 4 "dependency artifacts"
_t_uv_leaves_no_dependency_artifacts_in_the_skill_tree

finish_tests
