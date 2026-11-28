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
BANDS_JSON="$SKILL_DIR/bands.json"
readonly BANDS_JSON
BANDS_SCHEMA="$SKILL_DIR/bands.schema.json"
readonly BANDS_SCHEMA
SAMPLE_BLOCK='The quick brown fox jumps over the lazy dog. A cat sat on the soft mat today. The happy child plays with a yellow ball. A good friend can make a hard day easy.'
readonly SAMPLE_BLOCK
SAMPLE_TEXT="$SAMPLE_BLOCK $SAMPLE_BLOCK $SAMPLE_BLOCK $SAMPLE_BLOCK"
readonly SAMPLE_TEXT
SHORT_TEXT='The quick brown fox jumps over the lazy dog.'
readonly SHORT_TEXT

require_command uv "writing-lint is a PEP 723 script run through uv"
require_command python3 "config fixtures and results are JSON"
require_command check-jsonschema "band schema validation runs through check-jsonschema"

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

_run_main_stdin() { # <home> <nltk-data> <input> <stdout-file> <stderr-file> <args...>
  local home="$1" data="$2" input="$3" out="$4" err="$5"
  shift 5
  (cd "$REPO_ROOT" && HOME="$home" NLTK_DATA="$data" uv run --offline --script "$MAIN_PY" "$@") <"$input" >"$out" 2>"$err"
}

_run_schema_check() { # <instance> <stdout-file> <stderr-file>
  local instance="$1" out="$2" err="$3"
  check-jsonschema --schemafile "$BANDS_SCHEMA" "$instance" >"$out" 2>"$err"
}

_make_bands_fixture() { # <fixture> <mutation>
  python3 -c '
import json
import sys

source, destination, mutation = sys.argv[1:]
document = json.load(open(source))
profiles = document["profiles"]
if mutation == "unknown-key":
    profiles["general"]["bogus"] = True
elif mutation == "missing-threshold":
    del profiles["general"]["ari_max"]
elif mutation == "missing-profile":
    del profiles["commit-message"]
elif mutation == "extra-profile":
    profiles["extra"] = dict(profiles["general"])
elif mutation == "non-numeric-threshold":
    profiles["general"]["ari_max"] = "6.0"
else:
    raise SystemExit("unknown mutation: " + mutation)
with open(destination, "w") as handle:
    json.dump(document, handle, sort_keys=True, indent=2)
    handle.write("\n")
' "$BANDS_JSON" "$1" "$2"
}

_make_corpus_fixture() { # <nltk-data>
  mkdir -p "$1/corpora/cmudict"
  cat >"$1/corpora/cmudict/cmudict" <<'CMUDICT'
A 1 AH0
BALL 1 B AO1 L
BROWN 1 B R AW1 N
CAN 1 K AE1 N
CAT 1 K AE1 T
CHILD 1 CH AY1 L D
DAY 1 D EY1
DOG 1 D AO1 G
EASY 1 IY1 Z IY0
FOX 1 F AA1 K S
FRIEND 1 F R EH1 N D
GOOD 1 G UH1 D
HAPPY 1 HH AE1 P IY0
HARD 1 HH AA1 R D
JUMPS 1 JH AH1 M P S
LAZY 1 L EY1 Z IY0
MAKE 1 M EY1 K
MAT 1 M AE1 T
ON 1 AA1 N
OVER 1 OW1 V ER0
PLAYS 1 P L EY1 Z
QUICK 1 K W IH1 K
SAT 1 S AE1 T
SOFT 1 S AA1 F T
THE 1 DH AH0
TODAY 1 T AH0 D EY1
WITH 1 W IH1 DH
YELLOW 1 Y EH1 L OW0
CMUDICT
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

_t_analysis_pins_reference_scores_for_the_fixed_sample() {
  local home="$TMP_ROOT/analyze-home" data="$TMP_ROOT/analyze-nltk"
  local input="$TMP_ROOT/sample.txt" out="$TMP_ROOT/sample.out" err="$TMP_ROOT/sample.err"
  local actual expected rc=0
  mkdir -p "$home"
  _make_corpus_fixture "$data"
  printf '%s\n' "$SAMPLE_TEXT" >"$input"
  _run_main_stdin "$home" "$data" "$input" "$out" "$err" --analyze || rc=$?
  actual="$(python3 -c 'import json,sys; d=json.load(open(sys.argv[1])); print(*[d[k] for k in sys.argv[2:]], sep=" ")' "$out" words sentences flesch fk fog smog cli ari dale_chall gated profile scores_within_band)"
  expected='136 16 98.68 1.61 3.4 3.13 1.53 0.27 4.99 False general True'
  if [ "$rc" -eq 0 ] && [ "$actual" = "$expected" ]; then
    assert_pass "analysis pins the seven reference scores for the 136-word sample"
  else
    assert_fail "analysis pins the seven reference scores for the 136-word sample" \
      "rc=$rc actual=[$actual] expected=[$expected] stderr=[$(cat "$err")]"
  fi
}

_t_analysis_gates_short_inputs() {
  local home="$TMP_ROOT/gate-home" data="$TMP_ROOT/gate-nltk"
  local input="$TMP_ROOT/short.txt" out="$TMP_ROOT/short.out" err="$TMP_ROOT/short.err"
  local actual expected rc=0
  mkdir -p "$home"
  _make_corpus_fixture "$data"
  printf '%s\n' "$SHORT_TEXT" >"$input"
  _run_main_stdin "$home" "$data" "$input" "$out" "$err" --analyze || rc=$?
  actual="$(python3 -c 'import json,sys; d=json.load(open(sys.argv[1])); print(*[d[k] for k in sys.argv[2:]], sep=" ")' "$out" words sentences flesch fk fog smog cli ari dale_chall gated minimum_words minimum_sentences)"
  expected='9 1 None None None None None None None True 120 8'
  if [ "$rc" -eq 0 ] && [ "$actual" = "$expected" ]; then
    assert_pass "analysis withholds scores below 120 words or 8 sentences"
  else
    assert_fail "analysis withholds scores below 120 words or 8 sentences" \
      "rc=$rc actual=[$actual] expected=[$expected] stderr=[$(cat "$err")]"
  fi
}

_t_analysis_requires_corpus_before_scoring() {
  local home="$TMP_ROOT/no-corpus-home" data="$TMP_ROOT/no-corpus-nltk"
  local input="$TMP_ROOT/corpus-sample.txt" out="$TMP_ROOT/corpus.out"
  local err="$TMP_ROOT/corpus.err" text rc=0
  mkdir -p "$home" "$data/corpora"
  printf '%s\n' "$SAMPLE_TEXT" >"$input"
  _run_main_stdin "$home" "$data" "$input" "$out" "$err" --analyze || rc=$?
  text="$(cat "$err")"
  if [ "$rc" -ne 0 ] && [ ! -s "$out" ] && [[ "$text" == *NLTK_DATA* ]]; then
    assert_pass "analysis requires the cmudict corpus before scoring"
  else
    assert_fail "analysis requires the cmudict corpus before scoring" \
      "rc=$rc stdout=[$(cat "$out")] stderr=[$text]"
  fi
}

_t_band_profiles_are_ordered_from_tightest_to_loosest() {
  local actual expected rc=0
  actual="$(python3 -c 'import json,sys; p=json.load(open(sys.argv[1]))["profiles"]; maxima=("ari_max", "cli_max", "dale_chall_max", "fk_max", "fog_max", "smog_max"); ok=set(p)=={"commit-message", "general", "technical-docs"}; ok=ok and all(p["commit-message"][k] < p["general"][k] < p["technical-docs"][k] for k in maxima); ok=ok and p["commit-message"]["flesch_min"] > p["general"]["flesch_min"] > p["technical-docs"]["flesch_min"]; print("ok" if ok else "bad")' "$BANDS_JSON")" || rc=$?
  expected='ok'
  if [ "$rc" -eq 0 ] && [ "$actual" = "$expected" ]; then
    assert_pass "band profiles run from commit-message to general to technical-docs"
  else
    assert_fail "band profiles run from commit-message to general to technical-docs" \
      "rc=$rc actual=[$actual] expected=[$expected]"
  fi
}

_t_analysis_defaults_to_the_general_band() {
  local home="$TMP_ROOT/default-home" data="$TMP_ROOT/default-nltk"
  local input="$TMP_ROOT/default.txt" out="$TMP_ROOT/default.out"
  local err="$TMP_ROOT/default.err" actual expected rc=0
  mkdir -p "$home"
  _make_corpus_fixture "$data"
  printf '%s\n' "$SAMPLE_TEXT" >"$input"
  _run_main_stdin "$home" "$data" "$input" "$out" "$err" --analyze || rc=$?
  actual="$(python3 -c 'import json,sys; d=json.load(open(sys.argv[1])); print(d["profile"], d["band"]["flesch_min"], d["scores_within_band"])' "$out")"
  expected='general 70.0 True'
  if [ "$rc" -eq 0 ] && [ "$actual" = "$expected" ]; then
    assert_pass "analysis defaults to the general band"
  else
    assert_fail "analysis defaults to the general band" \
      "rc=$rc actual=[$actual] expected=[$expected] stderr=[$(cat "$err")]"
  fi
}

_t_analysis_selects_the_technical_docs_band() {
  local home="$TMP_ROOT/technical-home" data="$TMP_ROOT/technical-nltk"
  local input="$TMP_ROOT/technical.txt" out="$TMP_ROOT/technical.out"
  local err="$TMP_ROOT/technical.err" actual expected rc=0
  mkdir -p "$home"
  _make_corpus_fixture "$data"
  printf '%s\n' "$SAMPLE_TEXT" >"$input"
  _run_main_stdin "$home" "$data" "$input" "$out" "$err" --analyze --profile technical-docs || rc=$?
  actual="$(python3 -c 'import json,sys; d=json.load(open(sys.argv[1])); print(d["profile"], d["band"]["flesch_min"], d["scores_within_band"])' "$out")"
  expected='technical-docs 60.0 True'
  if [ "$rc" -eq 0 ] && [ "$actual" = "$expected" ]; then
    assert_pass "analysis selects the looser technical-docs band"
  else
    assert_fail "analysis selects the looser technical-docs band" \
      "rc=$rc actual=[$actual] expected=[$expected] stderr=[$(cat "$err")]"
  fi
}

_t_analysis_selects_the_commit_message_band() {
  local home="$TMP_ROOT/commit-home" data="$TMP_ROOT/commit-nltk"
  local input="$TMP_ROOT/commit.txt" out="$TMP_ROOT/commit.out"
  local err="$TMP_ROOT/commit.err" actual expected rc=0
  mkdir -p "$home"
  _make_corpus_fixture "$data"
  printf '%s\n' "$SAMPLE_TEXT" >"$input"
  _run_main_stdin "$home" "$data" "$input" "$out" "$err" --analyze --profile commit-message || rc=$?
  actual="$(python3 -c 'import json,sys; d=json.load(open(sys.argv[1])); print(d["profile"], d["band"]["flesch_min"], d["scores_within_band"])' "$out")"
  expected='commit-message 80.0 False'
  if [ "$rc" -eq 0 ] && [ "$actual" = "$expected" ]; then
    assert_pass "analysis selects the tighter commit-message band"
  else
    assert_fail "analysis selects the tighter commit-message band" \
      "rc=$rc actual=[$actual] expected=[$expected] stderr=[$(cat "$err")]"
  fi
}

_t_bands_json_validates_against_the_co_located_schema() {
  local out="$TMP_ROOT/bands-schema.out" err="$TMP_ROOT/bands-schema.err"
  local rc=0
  _run_schema_check "$BANDS_JSON" "$out" "$err" || rc=$?
  if [ "$rc" -eq 0 ]; then
    assert_pass "bands.json validates against its co-located schema"
  else
    assert_fail "bands.json validates against its co-located schema" \
      "rc=$rc stdout=[$(cat "$out")] stderr=[$(cat "$err")]"
  fi
}

_t_bands_schema_rejects_an_unknown_key() {
  local fixture="$TMP_ROOT/bands-unknown.json" out="$TMP_ROOT/bands-unknown.out"
  local err="$TMP_ROOT/bands-unknown.err" text rc=0
  _make_bands_fixture "$fixture" unknown-key
  _run_schema_check "$fixture" "$out" "$err" || rc=$?
  text="$(cat "$out") $(cat "$err")"
  if [ "$rc" -ne 0 ] && [[ "$text" == *bogus* ]]; then
    assert_pass "bands schema rejects an unknown key and names it"
  else
    assert_fail "bands schema rejects an unknown key and names it" \
      "rc=$rc stdout=[$(cat "$out")] stderr=[$text]"
  fi
}

_t_bands_schema_rejects_a_missing_threshold() {
  local fixture="$TMP_ROOT/bands-missing-threshold.json"
  local out="$TMP_ROOT/bands-missing-threshold.out"
  local err="$TMP_ROOT/bands-missing-threshold.err" text rc=0
  _make_bands_fixture "$fixture" missing-threshold
  _run_schema_check "$fixture" "$out" "$err" || rc=$?
  text="$(cat "$out") $(cat "$err")"
  if [ "$rc" -ne 0 ] && [[ "$text" == *ari_max* ]]; then
    assert_pass "bands schema rejects a profile missing a threshold and names it"
  else
    assert_fail "bands schema rejects a profile missing a threshold and names it" \
      "rc=$rc stdout=[$(cat "$out")] stderr=[$text]"
  fi
}

_t_bands_schema_rejects_a_missing_profile() {
  local fixture="$TMP_ROOT/bands-missing-profile.json"
  local out="$TMP_ROOT/bands-missing-profile.out"
  local err="$TMP_ROOT/bands-missing-profile.err" text rc=0
  _make_bands_fixture "$fixture" missing-profile
  _run_schema_check "$fixture" "$out" "$err" || rc=$?
  text="$(cat "$out") $(cat "$err")"
  if [ "$rc" -ne 0 ] && [[ "$text" == *commit-message* ]]; then
    assert_pass "bands schema requires all three profiles and names the missing one"
  else
    assert_fail "bands schema requires all three profiles and names the missing one" \
      "rc=$rc stdout=[$(cat "$out")] stderr=[$text]"
  fi
}

_t_bands_schema_rejects_an_extra_profile() {
  local fixture="$TMP_ROOT/bands-extra-profile.json"
  local out="$TMP_ROOT/bands-extra-profile.out"
  local err="$TMP_ROOT/bands-extra-profile.err" text rc=0
  _make_bands_fixture "$fixture" extra-profile
  _run_schema_check "$fixture" "$out" "$err" || rc=$?
  text="$(cat "$out") $(cat "$err")"
  if [ "$rc" -ne 0 ] && [[ "$text" == *extra* ]]; then
    assert_pass "bands schema rejects a fourth profile and names it"
  else
    assert_fail "bands schema rejects a fourth profile and names it" \
      "rc=$rc stdout=[$(cat "$out")] stderr=[$text]"
  fi
}

_t_bands_schema_rejects_a_non_numeric_threshold() {
  local fixture="$TMP_ROOT/bands-non-numeric.json"
  local out="$TMP_ROOT/bands-non-numeric.out"
  local err="$TMP_ROOT/bands-non-numeric.err" text rc=0
  _make_bands_fixture "$fixture" non-numeric-threshold
  _run_schema_check "$fixture" "$out" "$err" || rc=$?
  text="$(cat "$out") $(cat "$err")"
  if [ "$rc" -ne 0 ] && [[ "$text" == *ari_max* ]]; then
    assert_pass "bands schema rejects a string threshold and names it"
  else
    assert_fail "bands schema rejects a string threshold and names it" \
      "rc=$rc stdout=[$(cat "$out")] stderr=[$text]"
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

section 5 "readability analysis"
_t_analysis_pins_reference_scores_for_the_fixed_sample
_t_analysis_gates_short_inputs
_t_analysis_requires_corpus_before_scoring

section 6 "band profiles"
_t_band_profiles_are_ordered_from_tightest_to_loosest
_t_analysis_defaults_to_the_general_band
_t_analysis_selects_the_technical_docs_band
_t_analysis_selects_the_commit_message_band

section 7 "band profile schema"
_t_bands_json_validates_against_the_co_located_schema
_t_bands_schema_rejects_an_unknown_key
_t_bands_schema_rejects_a_missing_threshold
_t_bands_schema_rejects_a_missing_profile
_t_bands_schema_rejects_an_extra_profile
_t_bands_schema_rejects_a_non_numeric_threshold

finish_tests
