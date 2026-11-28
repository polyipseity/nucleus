#!/usr/bin/env bash
# Tests: run_nix_with_eval_cache_repair retries only the named defect class.
set -uo pipefail

SCRIPT_DIR="$(CDPATH='' cd -- "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"

# shellcheck source=test-lib.sh
. "$SCRIPT_DIR/test-lib.sh"
init_test_state
# The helper's EXIT trap uses the managed safe-delete path; give it scratch
# config and trash after HOME has been redirected to the test temp dir.
ensure_safe_rm_env

# shellcheck source=../../src/scripts/lib/lib.sh
. "$SCRIPT_DIR/../../src/scripts/lib/lib.sh"

# The helper must leave no stderr or status file behind; keep its temp files in
# one suite-owned directory so leftover files are visible to the assertions.
TMPDIR="$(mktemp -d)"
export TMPDIR

_ecr_attempts="$HOME/eval-cache-retry-attempts"
_ecr_configs="$HOME/eval-cache-retry-configs"
_ecr_out="$HOME/eval-cache-retry-stdout"
_ecr_err="$HOME/eval-cache-retry-stderr"
_ecr_codes=()
_ecr_messages=()
_ecr_outputs=()

_ecr_reset() {
  : >"$_ecr_attempts"
  : >"$_ecr_configs"
  : >"$_ecr_out"
  : >"$_ecr_err"
}

# Stand-in for nix: records each attempt with its NIX_CONFIG, then replays the
# scripted result. The retry contract needs no real nix binary.
# shellcheck disable=SC2329 # reason: dispatched indirectly through "$@" by the helper under test
_ecr_fake_nix() {
  local _n _code _msg _out
  _n=$(wc -l <"$_ecr_attempts")
  printf '%s\n' "$((_n + 1))" >>"$_ecr_attempts"
  printf '%s\n' "${NIX_CONFIG-<unset>}" >>"$_ecr_configs"
  _code="${_ecr_codes[$_n]:-64}"
  _msg="${_ecr_messages[$_n]:-}"
  _out="${_ecr_outputs[$_n]:-}"
  [ -z "$_out" ] || printf '%s\n' "$_out"
  [ -z "$_msg" ] || printf '%s\n' "$_msg" >&2
  return "$_code"
}

_ecr_run() {
  (
    NIX_CONFIG="$1"
    export NIX_CONFIG
    run_nix_with_eval_cache_repair _ecr_fake_nix
  ) >"$_ecr_out" 2>"$_ecr_err"
}

_ecr_attempt_count() {
  wc -l <"$_ecr_attempts"
}

_ecr_warning_count() {
  grep -c 'warning:' "$_ecr_err"
}

_ecr_assert_exit_code() { # <label> <expected> <actual>
  if [ "$2" -eq "$3" ]; then
    assert_pass "$1"
  else
    assert_fail "$1" "expected exit $2, got $3"
  fi
}

_ecr_assert_count() { # <label> <expected> <actual>
  if [ "$2" -eq "$3" ]; then
    assert_pass "$1"
  else
    assert_fail "$1" "expected count $2, got $3"
  fi
}

_ecr_assert_contains() { # <label> <literal> <file>
  if grep -q -F -- "$2" "$3"; then
    assert_pass "$1"
  else
    assert_fail "$1" "not found in $3: $2"
  fi
}

_ecr_assert_temp_clean() { # <label>
  local _leftover
  _leftover="$(find "$TMPDIR" -type f -print)"
  if [ -z "$_leftover" ]; then
    assert_pass "$1"
  else
    assert_fail "$1" "leftover files: $_leftover"
  fi
}

_ecr_assert_line_contains() { # <label> <literal> <line-number> <file>
  local _line
  _line="$(sed -n "${3}p" "$4")"
  case "$_line" in
  *"$2"*) assert_pass "$1" ;;
  *) assert_fail "$1" "line $3 of $4 lacks '$2': $_line" ;;
  esac
}

# Case 1: the named defect gets exactly one retry with eval-cache disabled.
_ecr_reset
_ecr_codes=(42 0)
_ecr_messages=("error: don't know how to recreate store derivation '/nix/store/aaa.drv'" "")
_ecr_outputs=("" "repair succeeded")
_ecr_run "max-jobs = 4
experimental-features = nix-command flakes"
_ecr_rc=$?
_ecr_assert_exit_code "named defect: successful retry returns zero" 0 "$_ecr_rc"
_ecr_assert_count "named defect: exactly two attempts" 2 "$(_ecr_attempt_count)"
_ecr_assert_count "named defect: exactly one warning" 1 "$(_ecr_warning_count)"
_ecr_assert_contains "named defect: warning names the defect" \
  "don't know how to recreate store derivation" "$_ecr_err"
_ecr_assert_contains "named defect: first error reaches caller stderr" \
  "don't know how to recreate store derivation" "$_ecr_err"
_ecr_assert_contains "named defect: retry success reaches caller stdout" \
  "repair succeeded" "$_ecr_out"
_ecr_assert_line_contains "named defect: first attempt keeps original NIX_CONFIG" \
  "max-jobs = 4" 1 "$_ecr_configs"
_ecr_assert_line_contains "named defect: retry adds eval-cache = false" \
  "eval-cache = false" 5 "$_ecr_configs"
_ecr_assert_line_contains "named defect: retry preserves other NIX_CONFIG settings" \
  "experimental-features = nix-command flakes" 4 "$_ecr_configs"
_ecr_assert_temp_clean "named defect: temp files cleaned up"

# Case 2: an unrelated failure is never retried.
_ecr_reset
_ecr_codes=(37)
_ecr_messages=("error: unrelated nix failure" "")
_ecr_outputs=("")
_ecr_run "max-jobs = 4"
_ecr_rc=$?
_ecr_assert_exit_code "unrelated failure: original exit code is returned" 37 "$_ecr_rc"
_ecr_assert_count "unrelated failure: zero retries" 1 "$(_ecr_attempt_count)"
_ecr_assert_count "unrelated failure: no warning" 0 "$(_ecr_warning_count)"
_ecr_assert_contains "unrelated failure: original error reaches caller stderr" \
  "unrelated nix failure" "$_ecr_err"
_ecr_assert_temp_clean "unrelated failure: temp files cleaned up"

# Case 3: a failed retry returns the first exit code and stops at two attempts.
_ecr_reset
_ecr_codes=(42 9)
_ecr_messages=("error: don't know how to recreate store derivation '/nix/store/bbb.drv'"
  "error: retry failed differently")
_ecr_outputs=("" "")
_ecr_run "max-jobs = 4"
_ecr_rc=$?
_ecr_assert_exit_code "failed retry: original exit code is returned" 42 "$_ecr_rc"
_ecr_assert_count "failed retry: no third attempt" 2 "$(_ecr_attempt_count)"
_ecr_assert_count "failed retry: exactly one warning" 1 "$(_ecr_warning_count)"
_ecr_assert_contains "failed retry: original error still reported" \
  "don't know how to recreate store derivation" "$_ecr_err"
_ecr_assert_contains "failed retry: retry error still reported" \
  "retry failed differently" "$_ecr_err"
_ecr_assert_temp_clean "failed retry: temp files cleaned up"

# Case 4: the success path adds no output.
_ecr_reset
_ecr_codes=(0)
_ecr_messages=("")
_ecr_outputs=("first-try output")
_ecr_run "max-jobs = 4"
_ecr_rc=$?
_ecr_assert_exit_code "first-try success: exit code is zero" 0 "$_ecr_rc"
_ecr_assert_count "first-try success: one attempt" 1 "$(_ecr_attempt_count)"
if [ "$(cat "$_ecr_out")" = "first-try output" ] && [ -z "$(cat "$_ecr_err")" ]; then
  assert_pass "first-try success: no extra output"
else
  assert_fail "first-try success: no extra output" \
    "stdout=$(cat "$_ecr_out") stderr=$(cat "$_ecr_err")"
fi
_ecr_assert_temp_clean "first-try success: temp files cleaned up"

finish_tests
