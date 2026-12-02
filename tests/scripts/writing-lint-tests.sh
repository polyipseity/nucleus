#!/usr/bin/env bash
# Focused tests for the writing-lint skeleton: CLI help, config migration, corpus probe,
# and the promise that uv leaves no dependency artifacts in the skill tree.

set -uo pipefail

SCRIPT_DIR="$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd -P)"
# shellcheck source=test-lib.sh
. "$SCRIPT_DIR/test-lib.sh"

REPO_ROOT="${NUCLEUS_REPO_ROOT:-$(CDPATH='' cd -- "$SCRIPT_DIR/../.." && pwd -P)}"
readonly REPO_ROOT

ensure_safe_rm_env

SKILL_DIR="$REPO_ROOT/src/users/default/agents/skills/writing-lint"
readonly SKILL_DIR
MAIN_PY="$SKILL_DIR/main.py"
readonly MAIN_PY
BANDS_JSON="$SKILL_DIR/bands.json"
readonly BANDS_JSON
BANDS_SCHEMA="$SKILL_DIR/bands.schema.json"
readonly BANDS_SCHEMA
CONFIG_SCHEMA="$SKILL_DIR/config.schema.json"
readonly CONFIG_SCHEMA
DEFAULT_CONFIG="$SKILL_DIR/config.default.json"
readonly DEFAULT_CONFIG
EM_DASH=$'\u2014'
readonly EM_DASH
SAMPLE_BLOCK='The quick brown fox jumps over the lazy dog. A cat sat on the soft mat today. The happy child plays with a yellow ball. A good friend can make a hard day easy.'
readonly SAMPLE_BLOCK
SAMPLE_TEXT="$SAMPLE_BLOCK $SAMPLE_BLOCK $SAMPLE_BLOCK $SAMPLE_BLOCK"
readonly SAMPLE_TEXT
SHORT_TEXT='The quick brown fox jumps over the lazy dog.'
readonly SHORT_TEXT
HARD_SENTENCE='The extraordinarily perplexing obfuscation necessitates an incomprehensibly convoluted implementation notwithstanding considerably heterogeneous considerations.'
readonly HARD_SENTENCE
HARD_TEXT=''
for _index in 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15 16; do
  HARD_TEXT="$HARD_TEXT $HARD_SENTENCE"
done
HARD_TEXT="${HARD_TEXT# }"
readonly HARD_TEXT

require_command uv "writing-lint is a PEP 723 script run through uv"
require_command python3 "config fixtures and results are JSON"
require_command check-jsonschema "band schema validation runs through check-jsonschema"

_writing_lint_pep723_deps() { # prints one dependency per line from main.py PEP 723
  python3 - "$MAIN_PY" <<'PY'
import sys
import tomllib
from pathlib import Path

path = Path(sys.argv[1])
lines = []
inside = False
for line in path.read_text(encoding="utf-8").splitlines():
    if line == "# /// script":
        inside = True
        continue
    if line == "# ///" and inside:
        break
    if inside:
        if line.startswith("# "):
            lines.append(line[2:])
        elif line == "#":
            lines.append("")
        else:
            lines.append(line.lstrip("#"))
data = tomllib.loads("\n".join(lines))
deps = data.get("dependencies")
if not isinstance(deps, list) or not deps:
    raise SystemExit(f"no PEP 723 dependencies in {path}")
for dep in deps:
    if not isinstance(dep, str) or not dep:
        raise SystemExit(f"invalid PEP 723 dependency in {path}: {dep!r}")
    print(dep)
PY
}

WRITING_LINT_WITH_ARGS=()
while IFS= read -r _dep; do
  WRITING_LINT_WITH_ARGS+=(--with "$_dep")
done < <(_writing_lint_pep723_deps)
unset _dep
readonly WRITING_LINT_WITH_ARGS

# Pin uv's cache before redirecting HOME for the corpus probes. uv resolves the
# script's pinned dependencies from this cache, and --offline forbids a fetch.
UV_CACHE_DIR="$(uv cache dir)"
export UV_CACHE_DIR

TMP_ROOT="$(mktemp -d)"
export TMP_ROOT

_run_main() { # <stdout-file> <stderr-file> <args...>
  local out="$1" err="$2"
  shift 2
  (cd "$REPO_ROOT" && PYTHONDONTWRITEBYTECODE=1 uv run --offline --script "$MAIN_PY" "$@") >"$out" 2>"$err"
}

_run_main_isolated() { # <home> <nltk-data> <stdout-file> <stderr-file> <args...>
  local home="$1" data="$2" out="$3" err="$4"
  shift 4
  (cd "$REPO_ROOT" && HOME="$home" NLTK_DATA="$data" PYTHONDONTWRITEBYTECODE=1 uv run --offline --script "$MAIN_PY" "$@") >"$out" 2>"$err"
}

_run_main_stdin() { # <home> <nltk-data> <input> <stdout-file> <stderr-file> <args...>
  local home="$1" data="$2" input="$3" out="$4" err="$5"
  shift 5
  (cd "$REPO_ROOT" && HOME="$home" NLTK_DATA="$data" PYTHONDONTWRITEBYTECODE=1 uv run --offline --script "$MAIN_PY" "$@") <"$input" >"$out" 2>"$err"
}

_run_schema_check() { # <instance> <stdout-file> <stderr-file> [schema-file]
  local instance="$1" out="$2" err="$3" schema="${4:-$BANDS_SCHEMA}"
  check-jsonschema --schemafile "$schema" "$instance" >"$out" 2>"$err"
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

_count_findings() { # <result-file> <kind>
  python3 -c '
import json
import os
import sys

if not os.path.getsize(sys.argv[1]):
    print("bad")
    raise SystemExit(0)
document = json.load(open(sys.argv[1]))
print(sum(1 for finding in document["findings"] if finding["kind"] == sys.argv[2]))
' "$1" "$2"
}

_result_paths() { # <result-file>
  python3 -c '
import json
import os
import sys

if not os.path.getsize(sys.argv[1]):
    print("bad")
    raise SystemExit(0)
document = json.load(open(sys.argv[1]))
print(",".join(sorted(os.path.basename(result["path"]) for result in document["results"])))
' "$1"
}

_warning_kinds() { # <result-file>
  python3 -c '
import json
import os
import sys

if not os.path.getsize(sys.argv[1]):
    print("bad")
    raise SystemExit(0)
document = json.load(open(sys.argv[1]))
print(",".join(sorted({warning["kind"] for warning in document["warnings"]})))
' "$1"
}

_changed_count() { # <result-file>
  python3 -c '
import json
import os
import sys

if not os.path.getsize(sys.argv[1]):
    print("bad")
    raise SystemExit(0)
document = json.load(open(sys.argv[1]))
print(len(document["changed"]))
' "$1"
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

LINT_HOME="$TMP_ROOT/lint-home"
LINT_NLTK="$TMP_ROOT/lint-nltk"
mkdir -p "$LINT_HOME"
_make_corpus_fixture "$LINT_NLTK"
readonly LINT_HOME LINT_NLTK

_run_lint() { # <stdout-file> <stderr-file> <args...>
  local out="$1" err="$2"
  shift 2
  (cd "$REPO_ROOT" && HOME="$LINT_HOME" NLTK_DATA="$LINT_NLTK" PYTHONDONTWRITEBYTECODE=1 uv run --offline --python 3.14 --script "$MAIN_PY" "$@") >"$out" 2>"$err"
}

_run_lint_stdin() { # <input> <stdout-file> <stderr-file> <args...>
  local input="$1" out="$2" err="$3"
  shift 3
  (cd "$REPO_ROOT" && HOME="$LINT_HOME" NLTK_DATA="$LINT_NLTK" PYTHONDONTWRITEBYTECODE=1 uv run --offline --python 3.14 --script "$MAIN_PY" "$@") <"$input" >"$out" 2>"$err"
}

_run_module() { # <stdout-file> <stderr-file> <args...>
  local out="$1" err="$2"
  shift 2
  (cd "$REPO_ROOT" && PYTHONPATH="$SKILL_DIR" NLTK_DATA="$LINT_NLTK" PYTHONDONTWRITEBYTECODE=1 uv run --offline --python 3.14 "${WRITING_LINT_WITH_ARGS[@]}" python -m writing_lint "$@") >"$out" 2>"$err"
}

_finding_summary() { # <result-file> <kind> <field>
  python3 -c '
import json
import os
import sys

if not os.path.getsize(sys.argv[1]):
    print("bad")
    raise SystemExit(0)
document = json.load(open(sys.argv[1]))
items = [item for item in document["findings"] if item["kind"] == sys.argv[2]]
print(",".join(str(item.get(sys.argv[3], "")) for item in items) if items else "none")
' "$1" "$2" "$3"
}

_finding_kinds() { # <result-file>
  python3 -c '
import json
import os
import sys

if not os.path.getsize(sys.argv[1]):
    print("bad")
    raise SystemExit(0)
document = json.load(open(sys.argv[1]))
print(",".join(sorted({item["kind"] for item in document["findings"]})))
' "$1"
}

_metric_presence() { # <result-file>
  python3 -c '
import json
import os
import sys

if not os.path.getsize(sys.argv[1]):
    print("bad")
    raise SystemExit(0)
document = json.load(open(sys.argv[1]))
keys = ("ari", "cli", "dale_chall", "flesch", "fk", "fog", "smog")
print("ok" if all(isinstance(document.get(key), (int, float)) for key in keys) else "bad")
' "$1"
}

_six_metrics_without_smog() { # <result-file>
  python3 -c '
import json
import os
import sys

if not os.path.getsize(sys.argv[1]):
    print("bad")
    raise SystemExit(0)
document = json.load(open(sys.argv[1]))
keys = ("ari", "cli", "dale_chall", "flesch", "fk", "fog")
print("ok" if document.get("smog") is None and document.get("gated") is False and all(isinstance(document.get(key), (int, float)) for key in keys) else "bad")
' "$1"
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

_t_test_preflight_declares_uv() {
  local _preflight="$REPO_ROOT/src/scripts/tests/test-lib.sh" _out
  _out=$(mktemp)
  sed -n '/^preflight_check()/,/^}/p' "$_preflight" >"$_out"
  if grep -qF 'require_command uv' "$_out"; then
    assert_pass "the POSIX test preflight declares uv"
  else
    assert_fail "the POSIX test preflight declares uv" "no require_command uv in preflight_check"
  fi
  rm -f "$_out"
}

_t_ci_provisions_and_caches_uv() {
  local _flake="$REPO_ROOT/src/flake.nix" _ci="$REPO_ROOT/.github/workflows/ci.yml"
  local _env="$REPO_ROOT/scripts/bootstrap-versions.env"
  local _mac_bootstrap _linux_bootstrap _ci_extract _out_dir _provision
  local _uv_key=no _mac_derived=no _linux_derived=no
  local _ci_env=no _ci_cache=no _ci_path=no
  _out_dir=$(mktemp -d)
  _mac_bootstrap="$_out_dir/mac.txt"
  _linux_bootstrap="$_out_dir/linux.txt"
  _ci_extract="$_out_dir/ci.txt"
  sed -n '/bootstrap-deps = pkgsMac.symlinkJoin/,/};/p' "$_flake" >"$_mac_bootstrap"
  sed -n '/bootstrap-deps = pkgsLinux.symlinkJoin/,/};/p' "$_flake" >"$_linux_bootstrap"
  cp "$_ci" "$_ci_extract"
  _provision="$(awk -v start='# --- PROVISION: POSIX -----------------------------------------------------' '
    $0 == start { inside = 1; next }
    /^# ---/ { inside = 0 }
    inside { print }
  ' "$_env")"
  if printf '%s\n' "$_provision" | grep -qE '^NUCLEUS_UV_VERSION='; then _uv_key=yes; fi
  if grep -qF 'bootstrapToolsForPlatform "provision" "darwin"' "$_mac_bootstrap"; then _mac_derived=yes; fi
  if grep -qF 'bootstrapToolsForPlatform "provision" "linux"' "$_linux_bootstrap"; then _linux_derived=yes; fi
  if grep -qF 'UV_CACHE_DIR:' "$_ci_extract"; then _ci_env=yes; fi
  if grep -qF 'actions/cache@' "$_ci_extract"; then _ci_cache=yes; fi
  if grep -qF "path: \${{ env.UV_CACHE_DIR }}" "$_ci_extract"; then _ci_path=yes; fi
  if [ "$_uv_key" = yes ] && [ "$_mac_derived" = yes ] && [ "$_linux_derived" = yes ] &&
    [ "$_ci_env" = yes ] && [ "$_ci_cache" = yes ] && [ "$_ci_path" = yes ]; then
    assert_pass "bootstrap provisions uv on both POSIX runners and CI caches its directory"
  else
    assert_fail "bootstrap provisions uv on both POSIX runners and CI caches its directory" \
      "env=$_uv_key mac=$_mac_derived linux=$_linux_derived ci_env=$_ci_env ci_cache=$_ci_cache ci_path=$_ci_path"
  fi
  rm -rf "$_out_dir"
}

_t_ci_warm_derives_writing_lint_deps_from_main_py() {
  local _ci="$REPO_ROOT/.github/workflows/ci.yml"
  local _warm _has_script _derives_from_main _has_module_warm _hardcoded_in_ci _hardcoded_in_suite _with_pin
  _warm="$(awk '
    /- name: Warm uv dependency cache/ { inside = 1 }
    inside && /^[[:space:]]*- name:/ && !/- name: Warm uv dependency cache/ { inside = 0 }
    inside { print }
  ' "$_ci")"
  _has_script=no
  _derives_from_main=no
  _has_module_warm=no
  _hardcoded_in_ci=no
  _hardcoded_in_suite=no
  _with_pin="--with '"
  if printf '%s\n' "$_warm" | grep -qF -- '--script' && printf '%s\n' "$_warm" | grep -qF 'writing-lint/main.py'; then _has_script=yes; fi
  if printf '%s\n' "$_warm" | grep -qF 'writing-lint/main.py' && printf '%s\n' "$_warm" | grep -qF 'dependencies'; then _derives_from_main=yes; fi
  if printf '%s\n' "$_warm" | grep -qF -- '--with' && printf '%s\n' "$_warm" | grep -qF "python -c 'pass'"; then _has_module_warm=yes; fi
  if printf '%s\n' "$_warm" | grep -qE 'jsonschema==|nltk==|textstat=='; then _hardcoded_in_ci=yes; fi
  if grep -qF -- "${_with_pin}jsonschema==" "$REPO_ROOT/tests/scripts/writing-lint-tests.sh" ||
    grep -qF -- "${_with_pin}nltk==" "$REPO_ROOT/tests/scripts/writing-lint-tests.sh" ||
    grep -qF -- "${_with_pin}textstat==" "$REPO_ROOT/tests/scripts/writing-lint-tests.sh"; then _hardcoded_in_suite=yes; fi
  if [ "$_has_script" = yes ] && [ "$_derives_from_main" = yes ] && [ "$_has_module_warm" = yes ] &&
    [ "$_hardcoded_in_ci" = no ] && [ "$_hardcoded_in_suite" = no ]; then
    assert_pass "CI warm and the test suite derive writing-lint deps from main.py PEP 723"
  else
    assert_fail "CI warm and the test suite derive writing-lint deps from main.py PEP 723" \
      "script=$_has_script derives_from_main=$_derives_from_main module_warm=$_has_module_warm hardcoded_in_ci=$_hardcoded_in_ci hardcoded_in_suite=$_hardcoded_in_suite"
  fi
}

_t_per_test_timings_are_always_emitted() {
  local _probe="$TMP_ROOT/timing-probe.sh" _out="$TMP_ROOT/timing-probe.out"
  local _second_line _second_ms
  cat >"$_probe" <<'PROBE'
#!/usr/bin/env bash
. "$1/tests/scripts/test-lib.sh"
assert_pass "timing probe first"
sleep 1
assert_pass "timing probe second"
finish_tests
PROBE
  bash "$_probe" "$REPO_ROOT" >"$_out" 2>&1
  _second_line="$(grep -E '^✓ timing probe second \[[0-9]+ ms\]$' "$_out")"
  _second_ms="$(printf '%s\n' "$_second_line" | grep -oE '[0-9]+')"
  if grep -qE '^✓ timing probe first \[[0-9]+ ms\]$' "$_out" &&
    [[ "$_second_ms" =~ ^[0-9]+$ ]] && [ "$_second_ms" -gt 0 ]; then
    assert_pass "each assertion prints a nonzero elapsed time without a verbose flag"
  else
    assert_fail "each assertion prints a nonzero elapsed time without a verbose flag" "output=[$(cat "$_out")]"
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

_t_help_documents_scope_ext_conservative_and_diff_source() {
  local out="$TMP_ROOT/help-modes.out" err="$TMP_ROOT/help-modes.err" text rc=0
  _run_main "$out" "$err" --help || rc=$?
  text="$(cat "$out")"
  if [ "$rc" -eq 0 ] && [[ "$text" == *"--scope"* ]] && [[ "$text" == *"--ext"* ]] &&
    [[ "$text" == *"--conservative"* ]] && [[ "$text" == *"unified diff"* ]]; then
    assert_pass "help documents scope, ext, conservative, and the diff input contract"
  else
    assert_fail "help documents scope, ext, conservative, and the diff input contract" \
      "rc=$rc stdout=[$text] stderr=[$(cat "$err")]"
  fi
}

_t_files_mode_reports_a_readability_finding_for_hard_prose() {
  local dir="$TMP_ROOT/files-mode" out="$TMP_ROOT/files.out" err="$TMP_ROOT/files.err"
  local actual rc=0
  mkdir -p "$dir"
  printf '%s\n' "$HARD_TEXT" >"$dir/notes.md"
  _run_lint "$out" "$err" --mode files "$dir/notes.md" || rc=$?
  actual="$(_count_findings "$out" readability)"
  if [ "$rc" -eq 0 ] && [ "$actual" = 1 ]; then
    assert_pass "files mode reports one readability finding for hard Markdown prose"
  else
    assert_fail "files mode reports one readability finding for hard Markdown prose" \
      "rc=$rc findings=$actual stderr=[$(cat "$err")]"
  fi
}

_t_stdin_mode_uses_the_named_virtual_extension() {
  local input="$TMP_ROOT/stdin.txt" out="$TMP_ROOT/stdin.out" err="$TMP_ROOT/stdin.err"
  local actual rc=0
  printf '%s\n' "$HARD_TEXT" >"$input"
  _run_lint_stdin "$input" "$out" "$err" --mode stdin --as .md || rc=$?
  actual="$(_count_findings "$out" readability)"
  if [ "$rc" -eq 0 ] && [ "$actual" = 1 ]; then
    assert_pass "stdin mode applies the virtual extension to piped text"
  else
    assert_fail "stdin mode applies the virtual extension to piped text" \
      "rc=$rc findings=$actual stderr=[$(cat "$err")]"
  fi
}

_t_diff_mode_analyzes_added_lines_and_names_the_file() {
  local input="$TMP_ROOT/added.diff" out="$TMP_ROOT/added.out" err="$TMP_ROOT/added.err"
  local actual rc=0
  {
    printf '%s\n' '--- a/notes.md' '+++ b/notes.md' '@@ -0,0 +1,16 @@'
    for _index in 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15 16; do
      printf '+%s\n' "$HARD_SENTENCE"
    done
  } >"$input"
  _run_lint_stdin "$input" "$out" "$err" --mode diff || rc=$?
  actual="$(python3 -c '
import json
import os
import sys

if not os.path.getsize(sys.argv[1]):
    print("bad")
    raise SystemExit(0)
document = json.load(open(sys.argv[1]))
findings = [item for item in document["findings"] if item["kind"] == "readability"]
print(findings[0]["path"] if len(findings) == 1 else "bad")
' "$out")"
  if [ "$rc" -eq 0 ] && [ "$actual" = notes.md ]; then
    assert_pass "diff mode analyzes added lines and names the file from the header"
  else
    assert_fail "diff mode analyzes added lines and names the file from the header" \
      "rc=$rc path=$actual stderr=[$(cat "$err")]"
  fi
}

_t_diff_mode_ignores_removed_lines() {
  local input="$TMP_ROOT/removed.diff" out="$TMP_ROOT/removed.out" err="$TMP_ROOT/removed.err"
  local actual rc=0
  {
    printf '%s\n' '--- a/notes.md' '+++ b/notes.md' '@@ -1,16 +0,0 @@'
    for _index in 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15 16; do
      printf '%s\n' "-$HARD_SENTENCE"
    done
  } >"$input"
  _run_lint_stdin "$input" "$out" "$err" --mode diff || rc=$?
  actual="$(_count_findings "$out" readability)"
  if [ "$rc" -eq 0 ] && [ "$actual" = 0 ]; then
    assert_pass "diff mode ignores removed lines"
  else
    assert_fail "diff mode ignores removed lines" \
      "rc=$rc findings=$actual stderr=[$(cat "$err")]"
  fi
}

_t_fenced_code_block_with_long_lines_has_no_readability_finding() {
  local dir="$TMP_ROOT/fenced" out="$TMP_ROOT/fenced.out" err="$TMP_ROOT/fenced.err"
  local actual rc=0
  mkdir -p "$dir"
  {
    printf '%s\n' '# Notes' '```text'
    printf '%s\n' "$HARD_TEXT"
    printf '%s\n' '```'
  } >"$dir/notes.md"
  _run_lint "$out" "$err" --mode files "$dir/notes.md" || rc=$?
  actual="$(_count_findings "$out" readability)"
  if [ "$rc" -eq 0 ] && [ "$actual" = 0 ]; then
    assert_pass "a fenced code block with long lines produces no readability finding"
  else
    assert_fail "a fenced code block with long lines produces no readability finding" \
      "rc=$rc findings=$actual stderr=[$(cat "$err")]"
  fi
}

_t_unfenced_hard_lines_have_a_readability_finding() {
  local dir="$TMP_ROOT/unfenced" out="$TMP_ROOT/unfenced.out" err="$TMP_ROOT/unfenced.err"
  local actual rc=0
  mkdir -p "$dir"
  {
    printf '%s\n' '# Notes'
    printf '%s\n' "$HARD_TEXT"
  } >"$dir/notes.md"
  _run_lint "$out" "$err" --mode files "$dir/notes.md" || rc=$?
  actual="$(_count_findings "$out" readability)"
  if [ "$rc" -eq 0 ] && [ "$actual" = 1 ]; then
    assert_pass "the same long lines outside a fence do produce a readability finding"
  else
    assert_fail "the same long lines outside a fence do produce a readability finding" \
      "rc=$rc findings=$actual stderr=[$(cat "$err")]"
  fi
}

_t_python_docstrings_are_analyzed_but_string_literals_are_not() {
  local dir="$TMP_ROOT/code-extract" out="$TMP_ROOT/code.out" err="$TMP_ROOT/code.err"
  local doc_actual literal_actual rc=0
  mkdir -p "$dir"
  {
    printf '%s\n' '"""'
    printf '%s\n' "$HARD_TEXT"
    printf '%s\n' '"""'
  } >"$dir/docstring.py"
  printf 'VALUE = "%s"\n' "$HARD_TEXT" >"$dir/literal.py"
  _run_lint "$out" "$err" --mode files "$dir/docstring.py" "$dir/literal.py" || rc=$?
  doc_actual="$(python3 -c '
import json
import os
import sys

if not os.path.getsize(sys.argv[1]):
    print("bad")
    raise SystemExit(0)
document = json.load(open(sys.argv[1]))
print(sum(1 for item in document["findings"] if item["kind"] == "readability" and item["path"].endswith("docstring.py")))
' "$out")"
  literal_actual="$(python3 -c '
import json
import os
import sys

if not os.path.getsize(sys.argv[1]):
    print("bad")
    raise SystemExit(0)
document = json.load(open(sys.argv[1]))
print(sum(1 for item in document["findings"] if item["kind"] == "readability" and item["path"].endswith("literal.py")))
' "$out")"
  if [ "$rc" -eq 0 ] && [ "$doc_actual" = 1 ] && [ "$literal_actual" = 0 ]; then
    assert_pass "code extraction reads docstrings and ignores plain string literals"
  else
    assert_fail "code extraction reads docstrings and ignores plain string literals" \
      "rc=$rc docstring=$doc_actual literal=$literal_actual stderr=[$(cat "$err")]"
  fi
}

_t_hash_comment_code_files_are_analyzed() {
  local dir="$TMP_ROOT/hash-comments" out="$TMP_ROOT/hash-comments.out"
  local err="$TMP_ROOT/hash-comments.err" ps_actual nix_actual rc=0
  mkdir -p "$dir"
  printf '# %s\n' "$HARD_TEXT" >"$dir/config.ps1"
  printf '# %s\n' "$HARD_TEXT" >"$dir/config.nix"
  _run_lint "$out" "$err" --mode files "$dir/config.ps1" "$dir/config.nix" || rc=$?
  ps_actual="$(python3 -c '
import json
import os
import sys

if not os.path.getsize(sys.argv[1]):
    print("bad")
    raise SystemExit(0)
document = json.load(open(sys.argv[1]))
print(sum(1 for item in document["findings"] if item["kind"] == "readability" and item["path"].endswith("config.ps1")))
' "$out")"
  nix_actual="$(python3 -c '
import json
import os
import sys

if not os.path.getsize(sys.argv[1]):
    print("bad")
    raise SystemExit(0)
document = json.load(open(sys.argv[1]))
print(sum(1 for item in document["findings"] if item["kind"] == "readability" and item["path"].endswith("config.nix")))
' "$out")"
  if [ "$rc" -eq 0 ] && [ "$ps_actual" = 1 ] && [ "$nix_actual" = 1 ]; then
    assert_pass "hash-comment code files contribute prose from PowerShell and Nix"
  else
    assert_fail "hash-comment code files contribute prose from PowerShell and Nix" \
      "rc=$rc powershell=$ps_actual nix=$nix_actual stderr=[$(cat "$err")]"
  fi
}

_t_data_files_contribute_only_prose_valued_fields() {
  local dir="$TMP_ROOT/data-extract" out="$TMP_ROOT/data.out" err="$TMP_ROOT/data.err"
  local actual rc=0
  mkdir -p "$dir"
  python3 -c '
import json
import sys

with open(sys.argv[2], "w") as handle:
    json.dump({"title": "Notes", "description": sys.argv[1]}, handle)
' "$HARD_TEXT" "$dir/data.json"
  _run_lint "$out" "$err" --mode files "$dir/data.json" || rc=$?
  actual="$(_count_findings "$out" readability)"
  if [ "$rc" -eq 0 ] && [ "$actual" = 1 ]; then
    assert_pass "data extraction reads prose-valued fields"
  else
    assert_fail "data extraction reads prose-valued fields" \
      "rc=$rc findings=$actual stderr=[$(cat "$err")]"
  fi
}

_t_sweep_defaults_to_markdown_and_code() {
  local dir="$TMP_ROOT/sweep-default" out="$TMP_ROOT/sweep-default.out"
  local err="$TMP_ROOT/sweep-default.err" actual rc=0
  mkdir -p "$dir"
  printf '%s\n' "$HARD_TEXT" >"$dir/notes.md"
  printf '# %s\n' "$HARD_TEXT" >"$dir/code.py"
  python3 -c '
import json
import sys

with open(sys.argv[1], "w") as handle:
    json.dump({"description": sys.argv[2]}, handle)
' "$dir/data.json" "$HARD_TEXT"
  _run_lint "$out" "$err" --mode sweep "$dir" || rc=$?
  actual="$(_result_paths "$out")"
  if [ "$rc" -eq 0 ] && [ "$actual" = 'code.py,notes.md' ]; then
    assert_pass "sweep defaults to Markdown and code, excluding data files"
  else
    assert_fail "sweep defaults to Markdown and code, excluding data files" \
      "rc=$rc paths=$actual stderr=[$(cat "$err")]"
  fi
}

_t_sweep_md_scope_narrows_the_file_set() {
  local dir="$TMP_ROOT/sweep-scope" out="$TMP_ROOT/sweep-scope.out" err="$TMP_ROOT/sweep-scope.err"
  local actual rc=0
  mkdir -p "$dir"
  printf '%s\n' "$HARD_TEXT" >"$dir/notes.md"
  printf '# %s\n' "$HARD_TEXT" >"$dir/code.py"
  _run_lint "$out" "$err" --mode sweep --scope md "$dir" || rc=$?
  actual="$(_result_paths "$out")"
  if [ "$rc" -eq 0 ] && [ "$actual" = notes.md ]; then
    assert_pass "scope md narrows sweep to Markdown"
  else
    assert_fail "scope md narrows sweep to Markdown" \
      "rc=$rc paths=$actual stderr=[$(cat "$err")]"
  fi
}

_t_sweep_ext_adds_an_extension_to_the_scope() {
  local dir="$TMP_ROOT/sweep-ext" out="$TMP_ROOT/sweep-ext.out" err="$TMP_ROOT/sweep-ext.err"
  local actual rc=0
  mkdir -p "$dir"
  printf '%s\n' "$HARD_TEXT" >"$dir/notes.md"
  printf '%s\n' "$HARD_TEXT" >"$dir/notes.rst"
  _run_lint "$out" "$err" --mode sweep --ext .rst "$dir" || rc=$?
  actual="$(_result_paths "$out")"
  if [ "$rc" -eq 0 ] && [ "$actual" = 'notes.md,notes.rst' ]; then
    assert_pass "ext adds an extension to the selected sweep scope"
  else
    assert_fail "ext adds an extension to the selected sweep scope" \
      "rc=$rc paths=$actual stderr=[$(cat "$err")]"
  fi
}

_t_sweep_all_scope_includes_data_and_unknown_text() {
  local dir="$TMP_ROOT/sweep-all" out="$TMP_ROOT/sweep-all.out" err="$TMP_ROOT/sweep-all.err"
  local actual rc=0
  mkdir -p "$dir"
  printf '%s\n' "$HARD_TEXT" >"$dir/notes.md"
  printf '# %s\n' "$HARD_TEXT" >"$dir/code.py"
  printf '%s\n' "$HARD_TEXT" >"$dir/notes.rst"
  python3 -c '
import json
import sys

with open(sys.argv[1], "w") as handle:
    json.dump({"description": sys.argv[2]}, handle)
' "$dir/data.json" "$HARD_TEXT"
  _run_lint "$out" "$err" --mode sweep --scope all "$dir" || rc=$?
  actual="$(_result_paths "$out")"
  if [ "$rc" -eq 0 ] && [ "$actual" = 'code.py,data.json,notes.md,notes.rst' ]; then
    assert_pass "scope all includes data files and unknown text formats"
  else
    assert_fail "scope all includes data files and unknown text formats" \
      "rc=$rc paths=$actual stderr=[$(cat "$err")]"
  fi
}

_t_binary_files_are_skipped_with_a_distinct_warning() {
  local dir="$TMP_ROOT/binary" out="$TMP_ROOT/binary.out" err="$TMP_ROOT/binary.err"
  local warnings paths rc=0
  mkdir -p "$dir"
  printf '%s\n' "$HARD_TEXT" >"$dir/notes.md"
  python3 -c 'import sys; open(sys.argv[1], "wb").write(bytes([0, 1, 2, 255]))' "$dir/blob.bin"
  _run_lint "$out" "$err" --mode sweep --scope all "$dir" || rc=$?
  warnings="$(_warning_kinds "$out")"
  paths="$(_result_paths "$out")"
  if [ "$rc" -eq 0 ] && [ "$warnings" = binary-skipped ] && [ "$paths" = notes.md ]; then
    assert_pass "binary files are skipped with a binary-skipped warning"
  else
    assert_fail "binary files are skipped with a binary-skipped warning" \
      "rc=$rc warnings=$warnings paths=$paths stderr=[$(cat "$err")]"
  fi
}

_t_unknown_text_files_get_their_own_warning_type() {
  local dir="$TMP_ROOT/unknown-text" out="$TMP_ROOT/unknown.out" err="$TMP_ROOT/unknown.err"
  local warnings paths rc=0
  mkdir -p "$dir"
  printf '%s\n' "$HARD_TEXT" >"$dir/notes.rst"
  _run_lint "$out" "$err" --mode sweep --scope all "$dir" || rc=$?
  warnings="$(_warning_kinds "$out")"
  paths="$(_result_paths "$out")"
  if [ "$rc" -eq 0 ] && [ "$warnings" = unknown-format ] && [ "$paths" = notes.rst ]; then
    assert_pass "unknown text files are swept with an unknown-format warning"
  else
    assert_fail "unknown text files are swept with an unknown-format warning" \
      "rc=$rc warnings=$warnings paths=$paths stderr=[$(cat "$err")]"
  fi
}

_t_suppression_without_reason_is_a_finding() {
  local dir="$TMP_ROOT/suppression-bad" out="$TMP_ROOT/suppression-bad.out"
  local err="$TMP_ROOT/suppression-bad.err" actual rc=0
  mkdir -p "$dir"
  {
    printf '%s\n' '<!-- agents-skill-writing-lint: ignore-line[readability] -->'
    printf '%s\n' "$HARD_TEXT"
  } >"$dir/notes.md"
  _run_lint "$out" "$err" --mode files "$dir/notes.md" || rc=$?
  actual="$(_count_findings "$out" suppression-without-reason)"
  if [ "$rc" -eq 0 ] && [ "$actual" = 1 ]; then
    assert_pass "a suppression marker without a reason is itself a finding"
  else
    assert_fail "a suppression marker without a reason is itself a finding" \
      "rc=$rc findings=$actual stderr=[$(cat "$err")]"
  fi
}

_t_empty_reason_html_comment_suppression_is_rejected() {
  local dir="$TMP_ROOT/suppression-empty-reason" out="$TMP_ROOT/suppression-empty.out"
  local err="$TMP_ROOT/suppression-empty.err" reasons readability rc=0
  mkdir -p "$dir"
  {
    printf '%s\n' '<!-- agents-skill-writing-lint: ignore-file[readability]: -->'
    printf '%s\n' "$HARD_TEXT"
  } >"$dir/notes.md"
  _run_lint "$out" "$err" --mode files "$dir/notes.md" || rc=$?
  reasons="$(_count_findings "$out" suppression-without-reason)"
  readability="$(_count_findings "$out" readability)"
  if [ "$rc" -eq 0 ] && [ "$reasons" = 1 ] && [ "$readability" = 1 ]; then
    assert_pass "an empty-reason HTML-comment suppression is rejected"
  else
    assert_fail "an empty-reason HTML-comment suppression is rejected" \
      "rc=$rc reasons=$reasons readability=$readability stderr=[$(cat "$err")]"
  fi
}

_t_suppression_with_reason_exempts_the_readability_finding() {
  local dir="$TMP_ROOT/suppression-good" out="$TMP_ROOT/suppression-good.out"
  local err="$TMP_ROOT/suppression-good.err" readability suppressions rc=0
  mkdir -p "$dir"
  {
    printf '%s\n' '<!-- agents-skill-writing-lint: ignore-file[readability]: owner approval -->'
    printf '%s\n' "$HARD_TEXT"
  } >"$dir/notes.md"
  _run_lint "$out" "$err" --mode files "$dir/notes.md" || rc=$?
  readability="$(_count_findings "$out" readability)"
  suppressions="$(python3 -c '
import json
import os
import sys

if not os.path.getsize(sys.argv[1]):
    print("bad")
    raise SystemExit(0)
document = json.load(open(sys.argv[1]))
print(len(document["results"][0]["suppressions"]))
' "$out")"
  if [ "$rc" -eq 0 ] && [ "$readability" = 0 ] && [ "$suppressions" = 1 ]; then
    assert_pass "a reasoned suppression exempts the readability finding and is recorded"
  else
    assert_fail "a reasoned suppression exempts the readability finding and is recorded" \
      "rc=$rc readability=$readability suppressions=$suppressions stderr=[$(cat "$err")]"
  fi
}

_t_autofix_applies_mechanical_fixes_without_conservative_rewrites() {
  local dir="$TMP_ROOT/autofix-mechanical" out="$TMP_ROOT/autofix-mechanical.out"
  local err="$TMP_ROOT/autofix-mechanical.err" changed actual rc=0
  mkdir -p "$dir"
  {
    printf '%s\n' '#  fix this heading   '
    printf '%s\n' 'A  a  b.   '
    printf '%s\n' ''
    printf '%s\n' '-  first' '*  second'
    printf '%s\n' ''
    printf '%s\n' 'hard wrapped' 'paragraph here'
  } >"$dir/notes.md"
  _run_lint "$out" "$err" --mode autofix "$dir/notes.md" || rc=$?
  changed="$(_changed_count "$out")"
  actual="$(cat "$dir/notes.md")"
  if [ "$rc" -eq 0 ] && [ "$changed" = 1 ] && [ "$actual" = '# Fix this heading
A a b.

- first
- second

hard wrapped paragraph here' ]; then
    assert_pass "autofix applies mechanical fixes without conservative rewrites"
  else
    assert_fail "autofix applies mechanical fixes without conservative rewrites" \
      "rc=$rc changed=$changed content=[$actual] stderr=[$(cat "$err")]"
  fi
}

_t_autofix_is_idempotent() {
  local dir="$TMP_ROOT/autofix-idempotent" out="$TMP_ROOT/autofix-idempotent.out"
  local err="$TMP_ROOT/autofix-idempotent.err" first second
  local changed after rc=0
  mkdir -p "$dir"
  printf '%s\n' 'Some  text  here.   ' >"$dir/notes.md"
  _run_lint "$out" "$err" --mode autofix "$dir/notes.md" || rc=$?
  first="$(cat "$dir/notes.md")"
  _run_lint "$out" "$err" --mode autofix "$dir/notes.md" || rc=$?
  second="$(cat "$dir/notes.md")"
  changed="$(_changed_count "$out")"
  after="$(cat "$dir/notes.md")"
  if [ "$rc" -eq 0 ] && [ "$first" = "$second" ] && [ "$changed" = 0 ] && [ "$after" = 'Some text here.' ]; then
    assert_pass "a second autofix pass makes no changes"
  else
    assert_fail "a second autofix pass makes no changes" \
      "rc=$rc changed=$changed first=[$first] second=[$second] stderr=[$(cat "$err")]"
  fi
}

_t_autofix_conservative_rewrites_are_explicit_and_idempotent() {
  local dir="$TMP_ROOT/autofix-conservative" out="$TMP_ROOT/autofix-conservative.out"
  local err="$TMP_ROOT/autofix-conservative.err" original actual changed rc=0
  mkdir -p "$dir"
  {
    printf '%s\n' 'We utilize the tool in order to work.'
    printf '%s\n' ''
    printf '%s\n' 'This considerably long sentence includes several clauses, and it continues with a coordinating conjunction that should probably be divided into two sentences for clarity and to keep the documentation readable for our readers today.'
  } >"$dir/notes.md"
  cp "$dir/notes.md" "$dir/original.md"
  _run_lint "$out" "$err" --mode autofix "$dir/notes.md" || rc=$?
  if ! cmp -s "$dir/notes.md" "$dir/original.md"; then
    assert_fail "conservative rewrites require the explicit flag" "file changed without --conservative"
    return
  fi
  _run_lint "$out" "$err" --mode autofix --conservative "$dir/notes.md" || rc=$?
  actual="$(cat "$dir/notes.md")"
  cp "$dir/notes.md" "$dir/rewritten.md"
  _run_lint "$out" "$err" --mode autofix --conservative "$dir/notes.md" || rc=$?
  changed="$(_changed_count "$out")"
  if [ "$rc" -eq 0 ] && [ "$actual" = 'We use the tool to work.

This considerably long sentence includes several clauses. It continues with a coordinating conjunction that should probably be divided into two sentences for clarity and to keep the documentation readable for our readers today.' ] &&
    [ "$changed" = 0 ] && cmp -s "$dir/notes.md" "$dir/rewritten.md"; then
    assert_pass "conservative rewrites are explicit and idempotent"
  else
    assert_fail "conservative rewrites are explicit and idempotent" \
      "rc=$rc changed=$changed content=[$actual] stderr=[$(cat "$err")]"
  fi
}

_t_autofix_skips_binary_files_with_a_warning() {
  local dir="$TMP_ROOT/autofix-binary" out="$TMP_ROOT/autofix-binary.out"
  local err="$TMP_ROOT/autofix-binary.err" warnings changed rc=0
  mkdir -p "$dir"
  python3 -c 'import sys; open(sys.argv[1], "wb").write(bytes([0, 1, 2, 255]))' "$dir/blob.bin"
  _run_lint "$out" "$err" --mode autofix "$dir/blob.bin" || rc=$?
  warnings="$(_warning_kinds "$out")"
  changed="$(_changed_count "$out")"
  if [ "$rc" -eq 0 ] && [ "$warnings" = binary-skipped ] && [ "$changed" = 0 ]; then
    assert_pass "autofix skips binary files with a binary-skipped warning"
  else
    assert_fail "autofix skips binary files with a binary-skipped warning" \
      "rc=$rc warnings=$warnings changed=$changed stderr=[$(cat "$err")]"
  fi
}

_t_all_seven_metrics_are_present() {
  local input="$TMP_ROOT/metrics.txt" out="$TMP_ROOT/metrics.out"
  local err="$TMP_ROOT/metrics.err" actual rc=0
  printf '%s\n' "$SAMPLE_TEXT" >"$input"
  _run_lint_stdin "$input" "$out" "$err" --analyze || rc=$?
  actual="$(_metric_presence "$out")"
  if [ "$rc" -eq 0 ] && [ "$actual" = ok ]; then
    assert_pass "analysis reports all seven readability metrics"
  else
    assert_fail "analysis reports all seven readability metrics" \
      "rc=$rc actual=$actual stderr=[$(cat "$err")]"
  fi
}

_t_familiar_word_list_excludes_common_words() {
  local input="$TMP_ROOT/familiar.txt" out="$TMP_ROOT/familiar.out"
  local err="$TMP_ROOT/familiar.err" actual rc=0
  printf '%s\n' 'the cat sat on the mat' >"$input"
  _run_lint_stdin "$input" "$out" "$err" --analyze || rc=$?
  actual="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["difficult_words"])' "$out" 2>/dev/null)"
  if [ "$rc" -eq 0 ] && [ "$actual" = 0 ]; then
    assert_pass "the ported familiar-word list excludes common words"
  else
    assert_fail "the ported familiar-word list excludes common words" \
      "rc=$rc actual=[$actual] stderr=[$(cat "$err")]"
  fi
}

_t_syllable_override_keeps_business_simple() {
  local input="$TMP_ROOT/syllables.txt" out="$TMP_ROOT/syllables.out"
  local err="$TMP_ROOT/syllables.err" actual rc=0
  printf '%s\n' 'business' >"$input"
  _run_lint_stdin "$input" "$out" "$err" --analyze || rc=$?
  actual="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["complex_words"])' "$out" 2>/dev/null)"
  if [ "$rc" -eq 0 ] && [ "$actual" = 0 ]; then
    assert_pass "the syllable override keeps business out of complex words"
  else
    assert_fail "the syllable override keeps business out of complex words" \
      "rc=$rc actual=[$actual] stderr=[$(cat "$err")]"
  fi
}

_t_smog_is_withheld_below_ten_sentences() {
  local input="$TMP_ROOT/smog-short.txt" out="$TMP_ROOT/smog-short.out"
  local err="$TMP_ROOT/smog-short.err" actual rc=0
  for _index in 1 2 3 4 5 6 7 8; do
    printf '%s\n' 'The quick brown fox jumps over the lazy dog with a yellow ball, a good friend, a soft mat today.' >>"$input"
  done
  _run_lint_stdin "$input" "$out" "$err" --analyze || rc=$?
  actual="$(_six_metrics_without_smog "$out")"
  if [ "$rc" -eq 0 ] && [ "$actual" = ok ]; then
    assert_pass "SMOG stays withheld below ten sentences while six metrics remain"
  else
    assert_fail "SMOG stays withheld below ten sentences while six metrics remain" \
      "rc=$rc actual=$actual stderr=[$(cat "$err")]"
  fi
}

_t_withheld_smog_keeps_the_band_verdict() {
  local input="$TMP_ROOT/smog-verdict.txt" out="$TMP_ROOT/smog-verdict.out"
  local err="$TMP_ROOT/smog-verdict.err" actual rc=0
  for _index in 1 2 3 4 5 6 7 8 9; do
    printf '%s\n' 'The cat and the dog play with a ball on a soft mat today.' >>"$input"
  done
  _run_lint_stdin "$input" "$out" "$err" --analyze || rc=$?
  actual="$(python3 -c '
import json
import os
import sys

if not os.path.getsize(sys.argv[1]):
    print("bad")
    raise SystemExit(0)
document = json.load(open(sys.argv[1]))
keys = ("ari", "cli", "dale_chall", "flesch", "fk", "fog")
print("ok" if document["smog"] is None and document["gated"] is False and
      document["scores_within_band"] is True and
      all(isinstance(document[key], (int, float)) for key in keys) else "bad")
' "$out" 2>/dev/null)"
  if [ "$rc" -eq 0 ] && [ "$actual" = ok ]; then
    assert_pass "a withheld SMOG keeps the band verdict on valid input"
  else
    assert_fail "a withheld SMOG keeps the band verdict on valid input" \
      "rc=$rc actual=[$actual] stderr=[$(cat "$err")]"
  fi
}

_t_bands_json_declares_direction_for_every_metric() {
  local actual expected rc=0
  actual="$(python3 -c 'import json,sys; d=json.load(open(sys.argv[1])); print(" ".join("%s:%s" % (k, d["directions"][k]) for k in sorted(d["directions"])))' "$BANDS_JSON")" || rc=$?
  expected='ari:above cli:above dale_chall:above fk:above flesch:below fog:above smog:above'
  if [ "$rc" -eq 0 ] && [ "$actual" = "$expected" ]; then
    assert_pass "bands declare an explicit direction for all seven metrics"
  else
    assert_fail "bands declare an explicit direction for all seven metrics" \
      "rc=$rc actual=[$actual] expected=[$expected]"
  fi
}

_t_band_direction_controls_the_verdict() {
  local fixture="$TMP_ROOT/bands-flipped.json" input="$TMP_ROOT/direction.txt"
  local out="$TMP_ROOT/direction.out" err="$TMP_ROOT/direction.err"
  local actual rc=0
  python3 -c '
import json
import sys

document = json.load(open(sys.argv[1]))
document["directions"]["flesch"] = "above"
with open(sys.argv[2], "w") as handle:
    json.dump(document, handle, sort_keys=True, indent=2)
' "$BANDS_JSON" "$fixture"
  printf '%s\n' "$SAMPLE_TEXT" >"$input"
  _run_lint_stdin "$input" "$out" "$err" --analyze --bands "$fixture" || rc=$?
  actual="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["scores_within_band"])' "$out" 2>/dev/null)"
  if [ "$rc" -eq 0 ] && [ "$actual" = False ]; then
    assert_pass "flipping a band direction flips the within-band verdict"
  else
    assert_fail "flipping a band direction flips the within-band verdict" \
      "rc=$rc actual=[$actual] stderr=[$(cat "$err")]"
  fi
}

_t_default_config_carries_reference_bands() {
  local out="$TMP_ROOT/default-schema.out" err="$TMP_ROOT/default-schema.err"
  local actual expected rc=0
  actual="$(python3 -c '
import json
import sys

bands = json.load(open(sys.argv[1]))["bands"]
print(" ".join("%s:%s:%s" % (key, bands[key]["limit"], str(bands[key]["below"]).lower()) for key in sorted(bands)))
' "$DEFAULT_CONFIG")" || rc=$?
  expected='ari:13.5:false cli:14.5:false dale_chall:8.8:false fk:13.0:false flesch:35.0:true fog:13.5:false smog:13.0:false'
  _run_schema_check "$DEFAULT_CONFIG" "$out" "$err" "$CONFIG_SCHEMA" || rc=$?
  if [ "$rc" -eq 0 ] && [ "$actual" = "$expected" ]; then
    assert_pass "the shipped default config carries the reference bands and validates"
  else
    assert_fail "the shipped default config carries the reference bands and validates" \
      "rc=$rc actual=[$actual] schema=[$(cat "$out") $(cat "$err")]"
  fi
}

_t_default_config_merges_under_repo_config() {
  local cfg="$TMP_ROOT/merge.json" out="$TMP_ROOT/merge.out" err="$TMP_ROOT/merge.err"
  local ids detail rc=0
  printf '%s\n' '{"version":1,"rules":{"em-dash":{"severity":"error"}}}' >"$cfg"
  _run_lint "$out" "$err" --effective-config --config "$cfg" || rc=$?
  ids="$(python3 -c 'import json,sys; print(",".join(sorted(json.load(open(sys.argv[1]))["rules"])))' "$out" 2>/dev/null)"
  detail="$(python3 -c '
import json
import sys

rules = json.load(open(sys.argv[1]))["rules"]
print(rules["em-dash"]["severity"], rules["em-dash"]["threshold"], rules["ai-filler"]["severity"])
' "$out" 2>/dev/null)"
  expected='ai-filler,em-dash,hedge,long-paragraph,long-sentence,nominalization,repeated-opening,rule-of-three'
  if [ "$rc" -eq 0 ] && [ "$ids" = "$expected" ] && [ "$detail" = 'error 0 warn' ]; then
    assert_pass "repo config merges over the shipped defaults without dropping rules"
  else
    assert_fail "repo config merges over the shipped defaults without dropping rules" \
      "rc=$rc ids=[$ids] detail=[$detail] stderr=[$(cat "$err")]"
  fi
}

_t_rule_severity_controls_findings() {
  local input="$TMP_ROOT/severity.txt" cfg="$TMP_ROOT/severity.json"
  local out="$TMP_ROOT/severity.out" err="$TMP_ROOT/severity.err"
  local level actual results="" rc=0
  printf 'The result is fast%sreliable. The team shipped it today.\n' "$EM_DASH" >"$input"
  for level in off warn error; do
    printf '{"version":1,"rules":{"em-dash":{"severity":"%s"}}}' "$level" >"$cfg"
    rc=0
    _run_lint_stdin "$input" "$out" "$err" --mode stdin --as .md --config "$cfg" || rc=$?
    actual="$(_finding_summary "$out" em-dash severity)"
    results="$results $level=$actual"
  done
  if [ "$results" = ' off=none warn=warn error=error' ]; then
    assert_pass "rule severity off, warn, and error change the finding output"
  else
    assert_fail "rule severity off, warn, and error change the finding output" \
      "results=[$results] stderr=[$(cat "$err")]"
  fi
}

_t_vocabulary_rules_flag_filler_and_hedges() {
  local input="$TMP_ROOT/vocabulary.txt" out="$TMP_ROOT/vocabulary.out"
  local err="$TMP_ROOT/vocabulary.err" kinds rc=0
  printf '%s\n' 'We leverage the tool to showcase results. It might perhaps seem somewhat useful.' >"$input"
  _run_lint_stdin "$input" "$out" "$err" --mode stdin --as .md || rc=$?
  kinds="$(_finding_kinds "$out")"
  if [ "$rc" -eq 0 ] && [[ "$kinds" == *ai-filler* ]] && [[ "$kinds" == *hedge* ]]; then
    assert_pass "vocabulary rules flag filler words and hedges"
  else
    assert_fail "vocabulary rules flag filler words and hedges" \
      "rc=$rc kinds=[$kinds] stderr=[$(cat "$err")]"
  fi
}

_t_punctuation_rules_flag_dash_and_rule_of_three() {
  local input="$TMP_ROOT/punctuation.txt" out="$TMP_ROOT/punctuation.out"
  local err="$TMP_ROOT/punctuation.err" kinds rc=0
  printf 'The tool is fast, secure, and reliable%sadoption grew.\n' "$EM_DASH" >"$input"
  _run_lint_stdin "$input" "$out" "$err" --mode stdin --as .md || rc=$?
  kinds="$(_finding_kinds "$out")"
  if [ "$rc" -eq 0 ] && [[ "$kinds" == *em-dash* ]] && [[ "$kinds" == *rule-of-three* ]]; then
    assert_pass "punctuation rules flag an em dash and a forced group of three"
  else
    assert_fail "punctuation rules flag an em dash and a forced group of three" \
      "rc=$rc kinds=[$kinds] stderr=[$(cat "$err")]"
  fi
}

_t_structure_rules_flag_four_patterns() {
  local input="$TMP_ROOT/structure.txt" out="$TMP_ROOT/structure.out"
  local err="$TMP_ROOT/structure.err" kinds rc=0
  python3 -c '
import sys

long_sentence = "The %s details are documented here." % " ".join(["useful"] * 100)
paragraph = " ".join([
    long_sentence,
    "The approach needs a second look before release.",
    "The approach also needs a name that fits.",
    "The implementation and configuration required evaluation of optimization.",
])
open(sys.argv[1], "w").write(paragraph + "\n")
' "$input"
  _run_lint_stdin "$input" "$out" "$err" --mode stdin --as .md || rc=$?
  kinds="$(_finding_kinds "$out")"
  if [ "$rc" -eq 0 ] && [[ "$kinds" == *long-sentence* ]] && [[ "$kinds" == *long-paragraph* ]] &&
    [[ "$kinds" == *repeated-opening* ]] && [[ "$kinds" == *nominalization* ]]; then
    assert_pass "structure rules flag long units, repeated openings, and nominalizations"
  else
    assert_fail "structure rules flag long units, repeated openings, and nominalizations" \
      "rc=$rc kinds=[$kinds] stderr=[$(cat "$err")]"
  fi
}

_t_both_entry_points_agree_on_findings() {
  local dir="$TMP_ROOT/entry-points" out="$TMP_ROOT/entry.out"
  local err="$TMP_ROOT/entry.err" module_out="$TMP_ROOT/module.out"
  local module_err="$TMP_ROOT/module.err" rc=0 module_rc=0
  mkdir -p "$dir"
  printf '%s\n' "$HARD_TEXT" >"$dir/notes.md"
  _run_lint "$out" "$err" --mode files "$dir/notes.md" || rc=$?
  _run_module "$module_out" "$module_err" --mode files "$dir/notes.md" || module_rc=$?
  if [ "$rc" -eq 0 ] && [ "$module_rc" -eq 0 ] && cmp -s "$out" "$module_out"; then
    assert_pass "the script entry point and python -m writing_lint agree on findings"
  else
    assert_fail "the script entry point and python -m writing_lint agree on findings" \
      "rc=$rc module_rc=$module_rc script=[$(head -c 160 "$out")] module=[$(head -c 160 "$module_out")] stderr=[$(cat "$module_err")]"
  fi
}

_t_abbreviation_aware_sentence_splitting() {
  local input="$TMP_ROOT/abbreviation.txt" out="$TMP_ROOT/abbreviation.out"
  local err="$TMP_ROOT/abbreviation.err" actual rc=0
  printf '%s\n' 'We used e.g. sample data. The next sentence is here.' >"$input"
  _run_lint_stdin "$input" "$out" "$err" --sentences || rc=$?
  actual="$(python3 -c 'import json,sys; d=json.load(open(sys.argv[1])); print(len(d), "|", d[0])' "$out" 2>/dev/null)"
  if [ "$rc" -eq 0 ] && [ "$actual" = '2 | We used e.g. sample data' ]; then
    assert_pass "sentence splitting keeps abbreviations intact"
  else
    assert_fail "sentence splitting keeps abbreviations intact" \
      "rc=$rc actual=[$actual] stderr=[$(cat "$err")]"
  fi
}

_t_markup_cleaning_removes_links_code_and_tables() {
  local input="$TMP_ROOT/markup.txt" out="$TMP_ROOT/markup.out"
  local err="$TMP_ROOT/markup.err" actual rc=0
  cat >"$input" <<'MARKUP'
# Notes
The [quick fox](https://example.invalid) jumps over the lazy dog.
`inline code` and more words here.
| col |
| --- |
| table content stays out |
```text
fenced content stays out
```
MARKUP
  _run_lint_stdin "$input" "$out" "$err" --extract || rc=$?
  actual="$(python3 -c '
import json
import sys

prose = json.load(open(sys.argv[1]))["prose"]
excluded = ("example.invalid", "inline code", "table content", "fenced content")
print("ok" if "quick fox" in prose and all(item not in prose for item in excluded) else "bad")
' "$out" 2>/dev/null)"
  if [ "$rc" -eq 0 ] && [ "$actual" = ok ]; then
    assert_pass "markdown cleaning keeps link labels but drops code, targets, and tables"
  else
    assert_fail "markdown cleaning keeps link labels but drops code, targets, and tables" \
      "rc=$rc actual=[$actual] stderr=[$(cat "$err")]"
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
_t_test_preflight_declares_uv
_t_ci_provisions_and_caches_uv
_t_ci_warm_derives_writing_lint_deps_from_main_py
_t_per_test_timings_are_always_emitted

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

section 8 "operation modes"
_t_help_documents_scope_ext_conservative_and_diff_source
_t_files_mode_reports_a_readability_finding_for_hard_prose
_t_stdin_mode_uses_the_named_virtual_extension
_t_diff_mode_analyzes_added_lines_and_names_the_file
_t_diff_mode_ignores_removed_lines

section 9 "per-format extraction"
_t_fenced_code_block_with_long_lines_has_no_readability_finding
_t_unfenced_hard_lines_have_a_readability_finding
_t_python_docstrings_are_analyzed_but_string_literals_are_not
_t_hash_comment_code_files_are_analyzed
_t_data_files_contribute_only_prose_valued_fields

section 10 "sweep scope and warnings"
_t_sweep_defaults_to_markdown_and_code
_t_sweep_md_scope_narrows_the_file_set
_t_sweep_ext_adds_an_extension_to_the_scope
_t_sweep_all_scope_includes_data_and_unknown_text
_t_binary_files_are_skipped_with_a_distinct_warning
_t_unknown_text_files_get_their_own_warning_type

section 11 "suppressions"
_t_suppression_without_reason_is_a_finding
_t_empty_reason_html_comment_suppression_is_rejected
_t_suppression_with_reason_exempts_the_readability_finding

section 12 "autofix tiers"
_t_autofix_applies_mechanical_fixes_without_conservative_rewrites
_t_autofix_is_idempotent
_t_autofix_conservative_rewrites_are_explicit_and_idempotent
_t_autofix_skips_binary_files_with_a_warning

section 13 "seven metrics and band direction"
_t_all_seven_metrics_are_present
_t_familiar_word_list_excludes_common_words
_t_syllable_override_keeps_business_simple
_t_smog_is_withheld_below_ten_sentences
_t_withheld_smog_keeps_the_band_verdict
_t_bands_json_declares_direction_for_every_metric
_t_band_direction_controls_the_verdict
_t_default_config_carries_reference_bands

section 14 "rules and defaults"
_t_default_config_merges_under_repo_config
_t_rule_severity_controls_findings
_t_vocabulary_rules_flag_filler_and_hedges
_t_punctuation_rules_flag_dash_and_rule_of_three
_t_structure_rules_flag_four_patterns

section 15 "entry points and ported extraction"
_t_both_entry_points_agree_on_findings
_t_abbreviation_aware_sentence_splitting
_t_markup_cleaning_removes_links_code_and_tables

finish_tests
