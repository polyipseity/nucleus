#!/usr/bin/env bash
# Unit tests for step-runner.sh functions in isolation.
# Covers registration arity and token validation, the applicability matrix, and
# --only-steps.

set -euo pipefail

SCRIPT_DIR="$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd -P)"
# shellcheck source=./test-lib.sh
. "$SCRIPT_DIR/test-lib.sh"

REPO_ROOT="$(CDPATH='' cd -- "$SCRIPT_DIR/../.." && pwd -P)"
STEP_RUNNER="$REPO_ROOT/src/scripts/lib/step-runner.sh"
readonly REPO_ROOT STEP_RUNNER

# ---- Spec A: Step ID registration (4-arg numeric form) ----

test_register_step_with_number() {
  local result
  result=$(
    . "$REPO_ROOT/src/scripts/lib/step-runner.sh"
    register_step "code-formatting" 1 "Code formatting" test_func
    echo "${_STEP_IDS[0]} ${_STEP_NUMBERS[0]} ${_STEP_NAMES[0]} ${_STEP_PLATFORMS[0]} ${_STEP_MODES[0]} ${_STEP_REQUIRES[0]}"
  )
  if echo "$result" | grep -q "code-formatting 1 Code formatting any any none"; then
    assert_pass "register_step stores id, number, name and undeclared any/any/none defaults"
  else
    assert_fail "register_step 4-arg" "Expected 'code-formatting 1 Code formatting any any none', got: $result"
  fi
}

test_register_step_multiple_with_ids() {
  local result
  result=$(
    . "$REPO_ROOT/src/scripts/lib/step-runner.sh"
    register_step "one" 1 "One" f1
    register_step "two" 2 "Two" f2
    register_step "three" 3 "Three" f3
    echo "${_STEP_IDS[*]} ${#_STEP_NUMBERS[@]}"
  )
  if echo "$result" | grep -q "one two three 3"; then
    assert_pass "register_step accumulates multiple steps with IDs"
  else
    assert_fail "register_step multiple IDs" "Expected 'one two three 3', got: $result"
  fi
}

test_register_step_declared_tokens() {
  local _result _tmp
  _tmp="$(mktemp -d)"
  trap 'rm -rf "$_tmp"' EXIT
  # WHY: the 6-arg declared form derives its number from the caller file's NN-
  # prefix, so it must be exercised from a fake NN- file (not the test's own file).
  cat >"$_tmp/05-fake.sh" <<EOF
. "$REPO_ROOT/src/scripts/lib/step-runner.sh"
register_step "fake" "Fake" fake_run posix full deployed-host
printf '%s %s %s %s %s\\n' "\${_STEP_NUMBERS[0]}" "\${_STEP_PLATFORMS[0]}" "\${_STEP_MODES[0]}" "\${_STEP_REQUIRES[0]}" "\${_STEP_IDS[0]}"
EOF
  _result="$(bash "$_tmp/05-fake.sh" 2>/dev/null)"
  rm -rf "$_tmp"
  trap - EXIT
  if [ "$_result" = "05 posix full deployed-host fake" ]; then
    assert_pass "register_step stores the declared platform, mode and requires tokens (6-arg)"
  else
    assert_fail "register_step declared tokens" "Expected '05 posix full deployed-host fake', got: '$_result'"
  fi
}

test_register_step_undeclared_defaults() {
  local _result _tmp
  _tmp="$(mktemp -d)"
  trap 'rm -rf "$_tmp"' EXIT
  cat >"$_tmp/06-fake.sh" <<EOF
. "$REPO_ROOT/src/scripts/lib/step-runner.sh"
register_step "plain" "Plain" plain_run
printf '%s %s %s %s\\n' "\${_STEP_NUMBERS[0]}" "\${_STEP_PLATFORMS[0]}" "\${_STEP_MODES[0]}" "\${_STEP_REQUIRES[0]}"
EOF
  _result="$(bash "$_tmp/06-fake.sh" 2>/dev/null)"
  rm -rf "$_tmp"
  trap - EXIT
  if [ "$_result" = "06 any any none" ]; then
    assert_pass "register_step 3-arg form defaults to any/any/none and derives the number"
  else
    assert_fail "register_step 3-arg defaults" "Expected '06 any any none', got: '$_result'"
  fi
}

# assert_register_step_rejects <expected-substring> <args...>
assert_register_step_rejects() {
  local _expected="$1"
  shift
  local _label="$1"
  shift
  local _exit=0 _out
  _out=$(bash -c '. "$1"; shift; register_step "$@"' _ "$STEP_RUNNER" "$@" 2>&1) || _exit=$?
  if [ "$_exit" -ne 0 ] && [[ "$_out" == *"$_expected"* ]]; then
    assert_pass "$_label"
  else
    assert_fail "$_label" "exit=$_exit output=[$_out]"
  fi
}

test_register_step_unknown_platform_token() {
  assert_register_step_rejects "unknown platform token 'darwin' (expected posix|windows|any)" \
    "register_step rejects an unknown platform token" \
    "bad" "Bad" run_bad darwin any none
}

test_register_step_unknown_mode_token() {
  assert_register_step_rejects "unknown mode token 'partial' (expected any|full|scoped)" \
    "register_step rejects an unknown mode token" \
    "bad" "Bad" run_bad any partial none
}

test_register_step_unknown_requires_token() {
  assert_register_step_rejects "unknown requires token 'gpu' (expected none|nix|network|sops-machine-key|deployed-host)" \
    "register_step rejects an unknown requires token" \
    "bad" "Bad" run_bad any any gpu
}

test_register_step_wrong_arity_errors() {
  local _exit=0
  bash -c '. "$1"; shift; register_step "$@"' _ "$STEP_RUNNER" a b c d e 2>/dev/null || _exit=$?
  if [ "$_exit" -ne 0 ]; then
    assert_pass "register_step rejects an unsupported arity (5 args)"
  else
    assert_fail "register_step arity" "Expected non-zero exit for 5 args, got: $_exit"
  fi
}

test_register_step_id_with_digits_errors() {
  local _exit=0
  bash -c '. "$1"; shift; register_step "$@"' _ "$STEP_RUNNER" "test-1-bad" 1 "Bad" true 2>/dev/null || _exit=$?
  if [ "$_exit" -ne 0 ]; then
    assert_pass "register_step with digit in ID errors (Spec A)"
  else
    assert_fail "register_step digit ID" "Expected non-zero exit for ID containing digit, got: $_exit"
  fi
}

test_register_step_empty_id_errors() {
  local _exit=0
  bash -c '. "$1"; shift; register_step "$@"' _ "$STEP_RUNNER" "" 1 "Empty" true 2>/dev/null || _exit=$?
  if [ "$_exit" -ne 0 ]; then
    assert_pass "register_step with empty ID errors (Spec A)"
  else
    assert_fail "register_step empty ID" "Expected non-zero exit for empty ID, got: $_exit"
  fi
}

test_register_step_non_numeric_number_errors() {
  local _exit=0
  bash -c '. "$1"; shift; register_step "$@"' _ "$STEP_RUNNER" "x" "not-a-number" "Name" true 2>/dev/null || _exit=$?
  if [ "$_exit" -ne 0 ]; then
    assert_pass "register_step 4-arg form requires a numeric number"
  else
    assert_fail "register_step numeric number" "Expected non-zero exit for non-numeric \$2, got: $_exit"
  fi
}

test_register_step_duplicate_id_errors() {
  local _exit=0
  bash -c '
    . "$1"
    register_step "dup" 1 "First" true
    register_step "dup" 2 "Second" true 2>/dev/null
  ' _ "$STEP_RUNNER" 2>/dev/null || _exit=$?
  if [ "$_exit" -ne 0 ]; then
    assert_pass "register_step duplicate ID errors (Spec A)"
  else
    assert_fail "register_step dup ID" "Expected non-zero exit for duplicate ID, got: $_exit"
  fi
}

test_register_step_duplicate_number_errors() {
  local _exit=0
  bash -c '
    . "$1"
    register_step "first" 1 "First" true
    register_step "second" 1 "Second" true 2>/dev/null
  ' _ "$STEP_RUNNER" 2>/dev/null || _exit=$?
  if [ "$_exit" -ne 0 ]; then
    assert_pass "register_step duplicate number errors (Spec A)"
  else
    assert_fail "register_step dup num" "Expected non-zero exit for duplicate number, got: $_exit"
  fi
}

# ---- Step number derivation (3-arg form) ----

test_register_step_derives_number_from_filename() {
  local _result _expected="05 fake_run" _tmp
  _tmp="$(mktemp -d)"
  trap 'rm -rf "$_tmp"' EXIT
  cat >"$_tmp/05-fake.sh" <<EOF
. "$REPO_ROOT/src/scripts/lib/step-runner.sh"
register_step "fake" "Fake" fake_run
printf "%s %s\\n" "\${_STEP_NUMBERS[0]}" "\${_STEP_FUNCS[0]}"
EOF
  _result="$(bash "$_tmp/05-fake.sh" 2>/dev/null)"
  rm -rf "$_tmp"
  trap - EXIT
  if [ "$_result" = "$_expected" ]; then
    assert_pass "register_step derives step number from NN- filename prefix"
  else
    assert_fail "register_step 3-arg derive" "Expected '$_expected', got: '$_result'"
  fi
}

test_register_step_no_prefix_errors() {
  local _exit=0 _result _tmp
  _tmp="$(mktemp -d)"
  trap 'rm -rf "$_tmp"' EXIT
  cat >"$_tmp/plain.sh" <<EOF
. "$REPO_ROOT/src/scripts/lib/step-runner.sh"
register_step "fake" "Fake" fake_run 2>/dev/null
_status=\$?
printf "count=%s\\n" "\${#_STEP_FUNCS[@]}"
exit "\$_status"
EOF
  _result="$(bash "$_tmp/plain.sh" 2>/dev/null)" || _exit=$?
  rm -rf "$_tmp"
  trap - EXIT
  if [ "$_exit" -ne 0 ] && echo "$_result" | grep -q 'count=0'; then
    assert_pass "register_step without NN- prefix errors and does not register"
  else
    assert_fail "register_step no-prefix" "Expected non-zero exit and count=0, got: exit=$_exit result=$_result"
  fi
}

# ---- Spec B: Applicability matrix (_step_run_state) ----
# Every probe runs in an isolated subshell so HAS_ARGS/ONLINE/ONLY_STEPS are set
# deterministically and no step is ever executed.

step_state() {
  local _has_args="$1" _online="$2" _only_steps="$3"
  shift 3
  HAS_ARGS="$_has_args" ONLINE="$_online" ONLY_STEPS_CSV="$_only_steps" bash -c '
    . "$1"; shift
    HAS_ARGS="$HAS_ARGS"; ONLINE="$ONLINE"
    ONLY_STEPS=()
    if [ -n "${ONLY_STEPS_CSV:-}" ]; then
      IFS="," read -r -a ONLY_STEPS <<<"$ONLY_STEPS_CSV"
    fi
    _step_run_state "$@"
  ' _ "$STEP_RUNNER" "$@"
}

test_run_state_platform() {
  local _off _posix _any
  _off="$(step_state false false "" x windows any none)"
  _posix="$(step_state false false "" x posix any none)"
  _any="$(step_state false false "" x any any none)"
  if [ "$_off" = "not applicable (platform: windows)" ] && [ -z "$_posix" ] && [ -z "$_any" ]; then
    assert_pass "platform applicability: windows is off-host, posix and any run"
  else
    assert_fail "platform applicability" "windows='$_off' posix='$_posix' any='$_any'"
  fi
}

test_run_state_mode() {
  local _scoped _full _scoped_off _full_off
  _scoped="$(step_state true false "" x any scoped none)"
  _full="$(step_state true false "" x any full none)"
  _scoped_off="$(step_state false false "" x any scoped none)"
  _full_off="$(step_state false false "" x any full none)"
  if [ -z "$_scoped" ] && [ "$_full" = "not applicable (mode: full)" ] &&
    [ "$_scoped_off" = "not applicable (mode: scoped)" ] && [ -z "$_full_off" ]; then
    assert_pass "mode applicability tracks the scoped/full run"
  else
    assert_fail "mode applicability" "scoped='$_scoped' full='$_full' scopedOff='$_scoped_off' fullOff='$_full_off'"
  fi
}

test_run_state_requires_network() {
  local _offline _online _none
  _offline="$(step_state false false "" x any any network)"
  _online="$(step_state false true "" x any any network)"
  _none="$(step_state false false "" x any any none)"
  if [ "$_offline" = "not applicable (requires: network)" ] && [ -z "$_online" ] && [ -z "$_none" ]; then
    assert_pass "requires applicability: network needs --online, none always runs"
  else
    assert_fail "requires network" "offline='$_offline' online='$_online' none='$_none'"
  fi
}

test_run_state_requires_nix() {
  local _stub_dir _off _on
  # Both branches are constructed, not observed. The negative case hides every
  # command; the positive case puts an executable stub nix on PATH. Probing only
  # the host's own PATH leaves the positive branch an observation -- it holds
  # because the runner happens to have nix installed, and a runner without it
  # would fail this for the wrong reason. Same construction as the
  # sops-machine-key case below, which overrides the resolver for the same reason.
  _stub_dir="$(mktemp -d)"
  : >"$_stub_dir/nix"
  chmod +x "$_stub_dir/nix"
  _off="$(
    . "$REPO_ROOT/src/scripts/lib/step-runner.sh"
    HAS_ARGS=false ONLINE=false ONLY_STEPS=()
    PATH=/nonexistent _step_run_state x any any nix
  )"
  _on="$(
    . "$REPO_ROOT/src/scripts/lib/step-runner.sh"
    HAS_ARGS=false ONLINE=false ONLY_STEPS=()
    PATH="$_stub_dir" _step_run_state x any any nix
  )"
  rm -rf "$_stub_dir"
  if [ "$_off" = "not applicable (requires: nix)" ] && [ -z "$_on" ]; then
    assert_pass "requires applicability: nix is probed on PATH"
  else
    assert_fail "requires nix" "off='$_off' on='$_on'"
  fi
}

test_run_state_requires_sops_machine_key() {
  local _dir _key _missing _off _on
  _dir="$(mktemp -d)"
  _key="$_dir/machine.txt"
  _missing="$_dir/absent-machine.txt"
  : >"$_key"
  # The gate is [ -f "$(nucleus_machine_age_key_path)" ] and that path is absolute
  # and host-derived, so HOME cannot move it. Override the resolver after sourcing
  # instead; step_state cannot inject a redefinition, so these probes hand-roll the
  # subshell the way the deployed-host sibling does.
  #
  # Both branches are forced. Testing only the host's own state compares two empty
  # strings on a host that has the key, which would still pass if the gate were
  # reverted to the legacy hardcoded path -- the one thing this guards against.
  _off="$(HAS_ARGS=false ONLINE=false ONLY_STEPS_CSV="" bash -c '
    . "$1"
    _probe="$2"
    HAS_ARGS="$HAS_ARGS"; ONLINE="$ONLINE"; ONLY_STEPS=()
    nucleus_machine_age_key_path() { printf "%s\n" "$_probe"; }
    _step_run_state x any any sops-machine-key
  ' _ "$STEP_RUNNER" "$_missing")"
  _on="$(HAS_ARGS=false ONLINE=false ONLY_STEPS_CSV="" bash -c '
    . "$1"
    _probe="$2"
    HAS_ARGS="$HAS_ARGS"; ONLINE="$ONLINE"; ONLY_STEPS=()
    nucleus_machine_age_key_path() { printf "%s\n" "$_probe"; }
    _step_run_state x any any sops-machine-key
  ' _ "$STEP_RUNNER" "$_key")"
  rm -rf "$_dir"
  if [ "$_off" = "not applicable (requires: sops-machine-key)" ] && [ -z "$_on" ]; then
    assert_pass "requires applicability: sops-machine-key tracks the machine age key"
  else
    assert_fail "requires sops-machine-key" "off='$_off' on='$_on'"
  fi
}

test_machine_age_key_path_honors_the_override() {
  local _out
  _out="$(
    # shellcheck disable=SC2030 # check-suppress:suppression_doc: subshell-local env override is intentional
    NUCLEUS_MACHINE_AGE_KEY_FILE=/tmp/override-only/machine.txt
    . "$REPO_ROOT/src/scripts/lib/lib.sh"
    nucleus_machine_age_key_path
  )"
  if [ "$_out" = "/tmp/override-only/machine.txt" ]; then
    assert_pass "nucleus_machine_age_key_path honors NUCLEUS_MACHINE_AGE_KEY_FILE"
  else
    assert_fail "nucleus_machine_age_key_path honors NUCLEUS_MACHINE_AGE_KEY_FILE" "got='$_out'"
  fi
}

test_machine_age_key_path_defaults_without_the_override() {
  local _out _expected _log_dir
  _out="$(
    . "$REPO_ROOT/src/scripts/lib/lib.sh"
    unset NUCLEUS_MACHINE_AGE_KEY_FILE
    nucleus_machine_age_key_path
  )"
  _log_dir="$(
    . "$REPO_ROOT/src/scripts/lib/lib.sh"
    unset NUCLEUS_MACHINE_AGE_KEY_FILE
    nucleus_system_log_dir
  )"
  _expected="$(dirname -- "$_log_dir")/sops/age/machine.txt"
  if [ "$_out" = "$_expected" ]; then
    assert_pass "nucleus_machine_age_key_path falls back to the derived host path"
  else
    assert_fail "nucleus_machine_age_key_path falls back to the derived host path" "got='$_out' want='$_expected'"
  fi
}

test_run_state_requires_deployed_host() {
  local _home _off _on _root
  _home="$(mktemp -d)"
  _off="$(HOME="$_home" HAS_ARGS=false ONLINE=false ONLY_STEPS_CSV="" bash -c '
    . "$1"
    HAS_ARGS="$HAS_ARGS"; ONLINE="$ONLINE"; ONLY_STEPS=()
    _step_run_state x any any deployed-host
  ' _ "$STEP_RUNNER")"
  _root="$(HOME="$_home" bash -c '. "$1" >/dev/null 2>&1; derive_nucleus_user_root' _ "$STEP_RUNNER")"
  mkdir -p "$_root"
  : >"$_root/method1-symlink-manifest.txt"
  _on="$(HOME="$_home" HAS_ARGS=false ONLINE=false ONLY_STEPS_CSV="" bash -c '
    . "$1"
    HAS_ARGS="$HAS_ARGS"; ONLINE="$ONLINE"; ONLY_STEPS=()
    _step_run_state x any any deployed-host
  ' _ "$STEP_RUNNER")"
  rm -rf "$_home"
  if [ "$_off" = "not applicable (requires: deployed-host)" ] && [ -z "$_on" ]; then
    assert_pass "requires applicability: deployed-host tracks the method-1 manifest"
  else
    assert_fail "requires deployed-host" "off='$_off' on='$_on'"
  fi
}

test_run_state_not_selected() {
  local _chosen _other
  _chosen="$(step_state false false "chosen" chosen any any none)"
  _other="$(step_state false false "chosen" other any any none)"
  if [ -z "$_chosen" ] && [ "$_other" = "not-selected" ]; then
    assert_pass "--only-steps marks every unselected step not-selected"
  else
    assert_fail "not-selected state" "chosen='$_chosen' other='$_other'"
  fi
}

test_run_state_selection_precedence() {
  local _state
  _state="$(step_state false false "chosen" other windows full nix)"
  if [ "$_state" = "not-selected" ]; then
    assert_pass "selection is reported before applicability"
  else
    assert_fail "selection precedence" "Expected 'not-selected', got '$_state'"
  fi
}

# ---- Spec C: --only-steps flag (via parse_args) ----

test_only_steps_equals_form() {
  local result
  result=$(
    . "$REPO_ROOT/src/scripts/lib/step-runner.sh"
    usage() { true; }
    register_step "alpha" 1 "Alpha" true
    register_step "beta" 2 "Beta" true
    parse_args "--only-steps=alpha,beta"
    echo "${ONLY_STEPS[*]}"
  )
  if echo "$result" | grep -q "alpha beta"; then
    assert_pass "--only-steps=alpha,beta populates ONLY_STEPS with two entries"
  else
    assert_fail "--only-steps equals" "Expected 'alpha beta', got: $result"
  fi
}

test_only_steps_empty_value() {
  local result
  result=$(
    . "$REPO_ROOT/src/scripts/lib/step-runner.sh"
    usage() { true; }
    register_step "alpha" 1 "Alpha" true
    _NUCLEUS_BUNDLE_FRESHNESS_NOTICED=1
    parse_args "--only-steps="
    echo "${#ONLY_STEPS[@]}"
  )
  if [ "$result" = "0" ]; then
    assert_pass "--only-steps= is a no-op (empty selection)"
  else
    assert_fail "--only-steps empty" "Expected 0 entries, got: $result"
  fi
}

test_only_steps_dedup() {
  local result
  result=$(
    . "$REPO_ROOT/src/scripts/lib/step-runner.sh"
    usage() { true; }
    register_step "alpha" 1 "Alpha" true
    parse_args "--only-steps=alpha,alpha"
    echo "${ONLY_STEPS[*]} ${#ONLY_STEPS[@]}"
  )
  if echo "$result" | grep -q "alpha 1"; then
    assert_pass "--only-steps=alpha,alpha deduplicates to one entry"
  else
    assert_fail "--only-steps dedup" "Expected 'alpha 1', got: $result"
  fi
}

test_only_steps_last_value_wins() {
  local result
  result=$(
    . "$REPO_ROOT/src/scripts/lib/step-runner.sh"
    usage() { true; }
    register_step "alpha" 1 "Alpha" true
    register_step "beta" 2 "Beta" true
    parse_args "--only-steps=alpha" "--only-steps=beta"
    echo "${ONLY_STEPS[*]}"
  )
  if echo "$result" | grep -q "beta" && ! echo "$result" | grep -q "alpha"; then
    assert_pass "--only-steps last value wins (no accumulation)"
  else
    assert_fail "--only-steps last-win" "Expected 'beta' only, got: $result"
  fi
}

test_only_steps_unknown_id_errors() {
  local _exit=0 _out
  _out=$(bash -c '
    . "$1"
    usage() { true; }
    register_step "alpha" 1 "Alpha" true
    parse_args "--only-steps=nonexistent-id"
  ' _ "$STEP_RUNNER" 2>&1) || _exit=$?
  if [ "$_exit" -ne 0 ] && [[ "$_out" == *"unknown step id 'nonexistent-id' in --only-steps (known: alpha)"* ]]; then
    assert_pass "--only-steps with an unknown id is a hard error"
  else
    assert_fail "--only-steps unknown" "exit=$_exit output=[$_out]"
  fi
}

# ---- Dispatch: declared applicability replaces skipping ----

test_run_all_steps_reports_not_applicable_and_passes() {
  local _out _exit=0
  _out=$(
    # shellcheck disable=SC2030,SC2031 # reason: PARALLEL_JOBS must be set in the subshell that sources step-runner; the change is scoped to that subshell
    export PARALLEL_JOBS=1
    . "$REPO_ROOT/src/scripts/lib/step-runner.sh"
    # shellcheck disable=SC2329 # reason: invoked indirectly via register_step function name
    step_ok() { return 0; }
    # shellcheck disable=SC2329 # reason: invoked indirectly via register_step function name
    step_off() {
      echo "MUST-NOT-RUN"
      return 0
    }
    register_step "one" 1 "One" step_ok
    register_step "win" 2 "Win" step_off
    # Simulate a windows-only declaration without the 6-arg form's filename requirement.
    _STEP_PLATFORMS[1]="windows"
    run_all_steps
    aggregate_results
  ) 2>&1 || _exit=$?
  if [ "$_exit" -eq 0 ] &&
    [[ "$_out" == *"=== [2] Win === not applicable (platform: windows)"* ]] &&
    [[ "$_out" != *"MUST-NOT-RUN"* ]]; then
    assert_pass "run_all_steps reports a not-applicable step, never runs it, and still passes"
  else
    assert_fail "run_all_steps not-applicable" "exit=$_exit output=[$_out]"
  fi
}

# ---- Argument parsing and shared helpers ----

test_parse_args_help() {
  local exit_code
  exit_code=0

  bash -c '
        . "$1"
        usage() { echo "usage: test"; }
        parse_args --help
    ' _ "$STEP_RUNNER" 2>/dev/null || exit_code=$?
  if [ "$exit_code" -ne 0 ] && [ "$exit_code" -ne 1 ]; then
    assert_fail "parse_args --help" "Unexpected exit code: $exit_code"
  else
    assert_pass "parse_args --help exits cleanly"
  fi
}

test_parse_args_scoped() {
  local result
  result=$(
    . "$REPO_ROOT/src/scripts/lib/step-runner.sh"
    usage() { true; }
    _NUCLEUS_BUNDLE_FRESHNESS_NOTICED=1
    parse_args --scoped
    echo "$SCOPED $HAS_ARGS"
  )
  if [ "$result" = "true true" ]; then
    assert_pass "parse_args --scoped sets SCOPED=true and HAS_ARGS=true"
  else
    assert_fail "parse_args --scoped" "Expected 'true true', got: $result"
  fi
}

test_parse_args_positions() {
  local result
  result=$(
    . "$REPO_ROOT/src/scripts/lib/step-runner.sh"
    usage() { true; }
    parse_args --fail-fast path/to/file.nix
    echo "$HAS_ARGS ${POSITIONAL_ARGS[*]}"
  )
  if echo "$result" | grep -q "true.*path/to/file.nix"; then
    assert_pass "parse_args captures positional args"
  else
    assert_fail "parse_args positions" "Expected 'true ...file.nix', got: $result"
  fi
}

test_aggregate_results_parses_exit_files() {
  local result
  result=$(

    . "$REPO_ROOT/src/scripts/lib/step-runner.sh"
    say() { echo "say: $*"; }
    error() { echo "error: $*" >&2; }
    _wave_init
    register_step "test" 1 "Test" test_func
    printf '%s' "0" >"$_wave_tmpdir/step-1.exit"
    printf '%s' "42" >"$_wave_tmpdir/step-1.time"
    printf '%s' "Test" >"$_wave_tmpdir/step-1.name"
    printf '%s' "100" >"$_wave_tmpdir/pipeline.wall_ms"
    # shellcheck disable=SC2317 # reason: aggregate_results calls exit, captured in subshell
    aggregate_results 2>&1 || true
  ) 2>&1
  if echo "$result" | grep -q "say: all checks passed." &&
    echo "$result" | grep -q "wall clock:" &&
    echo "$result" | grep -qE '[0-9]+\.[0-9]{3} s'; then
    assert_pass "aggregate_results parses exit files correctly"
  else
    assert_fail "aggregate_results" "Expected 'all checks passed', wall clock line, and decimal-second durations. Got: $result"
  fi
}

test_format_duration_s() {
  local result
  result=$(
    . "$REPO_ROOT/src/scripts/lib/step-runner.sh"
    _format_duration_s 4127
  )
  if [ "$result" = "4.127 s" ]; then
    assert_pass "_format_duration_s formats milliseconds as decimal seconds"
  else
    assert_fail "_format_duration_s" "Expected '4.127 s', got: $result"
  fi
}

test_step_now_ms_sub_second_precision() {
  local elapsed
  elapsed=$(
    . "$REPO_ROOT/src/scripts/lib/step-runner.sh"
    _start=$(_step_now_ms)
    sleep 0.05
    _end=$(_step_now_ms)
    echo $((_end - _start))
  )
  if [ "$elapsed" -ge 40 ] && [ "$elapsed" -lt 1000 ]; then
    assert_pass "_step_now_ms measures sub-second intervals"
  else
    assert_fail "_step_now_ms precision" "Expected elapsed in [40, 1000) ms, got: ${elapsed}ms"
  fi
}

test_run_all_steps_parallel_jobs_cap() {
  local _log _log_contents _run_exit=0
  _log=$(mktemp)
  (
    # shellcheck disable=SC2030,SC2031 # reason: PARALLEL_JOBS must be set in the subshell that sources step-runner; the change is scoped to that subshell
    export PARALLEL_JOBS=1
    . "$REPO_ROOT/src/scripts/lib/step-runner.sh"
    # shellcheck disable=SC2329 # reason: invoked indirectly via register_step function name
    step_one() {
      echo s1-start >>"$_log"
      sleep 0.1
      echo s1-end >>"$_log"
      return 0
    }
    # shellcheck disable=SC2329 # reason: invoked indirectly via register_step function name
    step_two() {
      echo s2-start >>"$_log"
      sleep 0.1
      echo s2-end >>"$_log"
      return 0
    }
    register_step "one" 1 "One" step_one
    register_step "two" 2 "Two" step_two
    run_all_steps
  ) >/dev/null 2>&1 || _run_exit=$?
  _log_contents=$(tr -d '\n' <"$_log")
  rm -f "$_log"
  if [ "$_run_exit" -eq 0 ] && [ "$_log_contents" = "s1-starts1-ends2-starts2-end" ]; then
    assert_pass "run_all_steps honors PARALLEL_JOBS=1 (sequential waves)"
  else
    assert_fail "parallel-jobs-cap" "Expected sequential log and exit 0, got log='$_log_contents' exit=$_run_exit"
  fi
}

# ---- Nix lock helper (Phase 9) ----
# nucleus_nix_locked serializes nix invocations across concurrent steps via a
# mkdir-based mutex (flock is unavailable on macOS).

test_nix_lock_runs_command_and_returns_exit() {
  local result
  result=$(
    . "$REPO_ROOT/src/scripts/lib/step-runner.sh"
    error() { echo "error: $*" >&2; }
    rm -rf "$NUCLEUS_NIX_LOCK"
    nucleus_nix_locked echo "locked-run"
    nucleus_nix_locked false
    echo "exit=$?"
    rm -rf "$NUCLEUS_NIX_LOCK"
  )
  if echo "$result" | grep -q "locked-run" && echo "$result" | grep -q "exit=1"; then
    assert_pass "nucleus_nix_locked runs the command and returns its exit code"
  else
    assert_fail "nix-lock-run" "Expected 'locked-run' and 'exit=1', got: $result"
  fi
}

test_nix_lock_recovers_stale() {
  local result
  result=$(
    . "$REPO_ROOT/src/scripts/lib/step-runner.sh"
    error() { echo "error: $*" >&2; }
    rm -rf "$NUCLEUS_NIX_LOCK"
    mkdir "$NUCLEUS_NIX_LOCK"
    printf '%s\n' "999999" >"$NUCLEUS_NIX_LOCK/pid" # dead PID
    nucleus_nix_locked echo "stale-recovered"
    rm -rf "$NUCLEUS_NIX_LOCK"
  )
  if echo "$result" | grep -q "stale-recovered"; then
    assert_pass "nucleus_nix_locked reclaims a stale lock from a dead owner"
  else
    assert_fail "nix-lock-stale" "Expected 'stale-recovered', got: $result"
  fi
}

test_nix_lock_serializes() {
  # Two concurrent acquisitions must not overlap: the second starts only
  # after the first releases. Use a counter file: holder increments and
  # signals ready, second must see the held count and wait.
  local result
  result=$(
    . "$REPO_ROOT/src/scripts/lib/step-runner.sh"
    error() { echo "error: $*" >&2; }
    rm -rf "$NUCLEUS_NIX_LOCK"
    local _counter _ready_file
    _counter=$(mktemp) || exit 1
    _ready_file=$(mktemp) || exit 1
    (
      # shellcheck disable=SC2016 # reason: $1/$2 are sh -c positional params, not shell expansion
      nucleus_nix_locked sh -c 'echo 1 >> "$1"; echo ready > "$2"; sleep 0.1; echo 2 >> "$1"' _ "$_counter" "$_ready_file"
    ) &
    local _holder=$!
    while [ ! -s "$_ready_file" ]; do
      sleep 0.01
    done
    # shellcheck disable=SC2016 # reason: $1 is sh -c positional param, not shell expansion
    nucleus_nix_locked sh -c 'echo 3 >> "$1"' _ "$_counter"
    wait "$_holder"
    rm -rf "$NUCLEUS_NIX_LOCK"
    cat "$_counter"
    rm -f "$_counter" "$_ready_file"
  )
  # Holder writes 1, sleeps, writes 2; second must wait for release, so
  # order is strictly 1 2 3 (never 1 3 2).
  if printf '%s\n' "$result" | grep -qx '1\|2\|3' && [ "$(printf '%s\n' "$result" | tr -d ' \n')" = "123" ]; then
    assert_pass "nucleus_nix_locked serializes concurrent nix invocations"
  else
    assert_fail "nix-lock-serial" "Expected order 123, got: $result"
  fi
}

# ---- nixpkgs pinning: a pre-set pin must still reach NIX_PATH ----

# WHY: the pin is a no-op without NIX_PATH, so this asserts on NIX_PATH and not
# only on the pin variable. A pre-set NUCLEUS_PINNED_NIXPKGS skips the build,
# and the old early return exported neither variable, leaving the caller's
# "<nixpkgs>" resolving to the machine's channel instead of the flake's.
test_nucleus_pin_nixpkgs_exports_nix_path_when_prepinned() {
  local result
  # WHY: assigned and exported here rather than inside the $( ) below, because a
  # modification made in that subshell would never reach the call.
  local NUCLEUS_PINNED_NIXPKGS=/tmp/nucleus-prepinned
  export NUCLEUS_PINNED_NIXPKGS
  result=$(
    . "$REPO_ROOT/src/scripts/lib/step-runner.sh"
    nucleus_pin_nixpkgs "$REPO_ROOT"
    echo "NIX_PATH=${NIX_PATH:-}"
  )
  if echo "$result" | grep -q "NIX_PATH=nixpkgs=/tmp/nucleus-prepinned"; then
    assert_pass "a pre-set pin still exports NIX_PATH to the caller's steps"
  else
    assert_fail "pin-prepinned-nix-path" "Expected 'NIX_PATH=nixpkgs=/tmp/nucleus-prepinned', got: $result"
  fi
}

# ---- Timeout multipliers ----

test_register_step_default_timeout_multiplier() {
  local result
  result=$(
    . "$REPO_ROOT/src/scripts/lib/step-runner.sh"
    register_step "plain" 1 "Plain" plain_run
    printf '%s %s\n' "${_STEP_TIMEOUT_MULTIPLIERS[0]}" "${_STEP_TIMEOUT_SCOPES[0]}"
  )
  if [ "$result" = "1 any" ]; then
    assert_pass "register_step defaults timeout multiplier to 1 and scope to any"
  else
    assert_fail "register_step default timeout multiplier" "Expected '1 any', got: $result"
  fi
}

test_register_step_explicit_timeout_multiplier() {
  local result _tmp
  _tmp="$(mktemp -d)"
  trap 'rm -rf "$_tmp"' EXIT
  cat >"$_tmp/05-fake.sh" <<EOF
. "$REPO_ROOT/src/scripts/lib/step-runner.sh"
register_step "slow" "Slow" slow_run any any none 1.5 darwin
printf '%s %s %s\n' "\${_STEP_TIMEOUT_MULTIPLIERS[0]}" "\${_STEP_TIMEOUT_SCOPES[0]}" "\$(_step_effective_timeout_seconds 600 "\${_STEP_TIMEOUT_MULTIPLIERS[0]}" "\${_STEP_TIMEOUT_SCOPES[0]}" darwin)"
EOF
  result="$(bash "$_tmp/05-fake.sh" 2>/dev/null)"
  rm -rf "$_tmp"
  trap - EXIT
  if [ "$result" = "1.5 darwin 900" ]; then
    assert_pass "register_step stores an explicit multiplier and computes the effective timeout"
  else
    assert_fail "register_step explicit timeout multiplier" "Expected '1.5 darwin 900', got: $result"
  fi
}

test_register_step_platform_scoped_timeout_multiplier() {
  local on_darwin on_linux
  on_darwin=$(
    . "$REPO_ROOT/src/scripts/lib/step-runner.sh"
    _step_effective_timeout_seconds 600 1.5 darwin darwin
  )
  on_linux=$(
    . "$REPO_ROOT/src/scripts/lib/step-runner.sh"
    _step_effective_timeout_seconds 600 1.5 darwin linux
  )
  if [ "$on_darwin" = "900" ] && [ "$on_linux" = "600" ]; then
    assert_pass "platform-scoped timeout multiplier applies only on its target platform"
  else
    assert_fail "platform-scoped timeout multiplier" "darwin=$on_darwin linux=$on_linux"
  fi
}

test_step_timeout_base_times_multiplier() {
  local result
  result=$(
    . "$REPO_ROOT/src/scripts/lib/step-runner.sh"
    printf '%s %s %s\n' \
      "$(_step_effective_timeout_seconds 600 1 any)" \
      "$(_step_effective_timeout_seconds 300 1.5 any)" \
      "$(_step_effective_timeout_seconds 0 1.5 any)"
  )
  if [ "$result" = "600 450 0" ]; then
    assert_pass "effective step timeout is base * multiplier (NUCLEUS_STEP_TIMEOUT override as base)"
  else
    assert_fail "effective step timeout is base * multiplier" "Expected '600 450 0', got: $result"
  fi
}

test_register_step_timeout_multiplier_unknown_scope_rejected() {
  assert_register_step_rejects "unknown timeout scope token 'macos' (expected any|posix|windows|darwin|linux)" \
    "register_step rejects an unknown timeout scope token" \
    "bad" "Bad" run_bad any any none 1.5 macos
}

test_register_step_timeout_multiplier_invalid_rejected() {
  assert_register_step_rejects "timeout multiplier must be a positive number" \
    "register_step rejects an invalid timeout multiplier" \
    "bad" "Bad" run_bad any any none nope darwin
}

# ---- Run tests ----
section 1 "Framework core unit tests (POSIX)"
echo "Registration arity, token validation, applicability matrix, --only-steps."
echo ""

test_register_step_with_number
test_register_step_multiple_with_ids
test_register_step_declared_tokens
test_register_step_undeclared_defaults
test_register_step_unknown_platform_token
test_register_step_unknown_mode_token
test_register_step_unknown_requires_token
test_register_step_wrong_arity_errors
test_register_step_id_with_digits_errors
test_register_step_empty_id_errors
test_register_step_non_numeric_number_errors
test_register_step_duplicate_id_errors
test_register_step_duplicate_number_errors

echo "--- Timeout multipliers ---"
test_register_step_default_timeout_multiplier
test_register_step_explicit_timeout_multiplier
test_register_step_platform_scoped_timeout_multiplier
test_step_timeout_base_times_multiplier
test_register_step_timeout_multiplier_unknown_scope_rejected
test_register_step_timeout_multiplier_invalid_rejected

echo "--- Step number derivation (3-arg form) ---"
test_register_step_derives_number_from_filename
test_register_step_no_prefix_errors

echo "--- Applicability matrix ---"
test_run_state_platform
test_run_state_mode
test_run_state_requires_network
test_run_state_requires_nix
test_run_state_requires_sops_machine_key
test_machine_age_key_path_honors_the_override
test_machine_age_key_path_defaults_without_the_override
test_run_state_requires_deployed_host
test_run_state_not_selected
test_run_state_selection_precedence

echo "--- --only-steps flag ---"
test_only_steps_equals_form
test_only_steps_empty_value
test_only_steps_dedup
test_only_steps_last_value_wins
test_only_steps_unknown_id_errors

# A fail-fast abort exits before aggregate_results, which is the only other place
# captured step output is replayed; the failing step's output must still be shown.
test_run_all_steps_fail_fast_reports_failed_step() {
  local _out _exit=0
  _out=$(
    # shellcheck disable=SC2030,SC2031 # reason: FAIL_FAST must be set in the subshell that sources step-runner; the change is scoped to that subshell
    export FAIL_FAST=true
    . "$REPO_ROOT/src/scripts/lib/step-runner.sh"
    # shellcheck disable=SC2329 # reason: invoked indirectly via register_step function name
    step_bad() {
      echo "why-it-failed"
      return 1
    }
    register_step "bad" 1 "Bad step" step_bad
    run_all_steps 2>&1
  ) || _exit=$?
  if [ "$_exit" -eq 1 ] &&
    [[ "$_out" == *"why-it-failed"* ]] &&
    [[ "$_out" == *"Bad step"* ]] &&
    [[ "$_out" == *"some checks failed: steps 1 "* ]]; then
    assert_pass "a fail-fast abort reports the failing step and its output"
  else
    assert_fail "run_all_steps fail-fast report" "exit=$_exit output=[$_out]"
  fi
}

# The step FIFO is an internal detail, but a runner that leaves it outside its own
# wave directory depends on the host's deletion transport: a transport that cannot
# move a FIFO returns non-zero, and `set -e` then kills the step before it records
# its exit status, so every step reports as failed while its own body prints a pass.
# The shim reproduces that transport deterministically instead of observing the
# host's own rm, which behaves differently inside and outside the srt sandbox.
test_run_step_survives_fifo_hostile_rm() {
  local _out _exit=0 _shim_dir _real_rm
  _shim_dir="$(mktemp -d)"
  _real_rm="$(command -v rm)"
  cat >"$_shim_dir/rm" <<EOF
#!/usr/bin/env bash
for _shim_arg in "\$@"; do
  if [ -p "\$_shim_arg" ]; then
    printf 'shim rm: cannot move FIFO %s\\n' "\$_shim_arg" >&2
    exit 1
  fi
done
exec "$_real_rm" "\$@"
EOF
  chmod +x "$_shim_dir/rm"
  # WHY a separate process with its own set -e: a command substitution that is
  # the left operand of `||` runs with errexit suppressed, and that suppression
  # reaches the background step subshells too. Reaching the runner from this
  # file directly, as the other dispatch tests do, cannot reproduce the failure.
  cat >"$_shim_dir/driver.sh" <<'EOF'
set -euo pipefail
REPO_ROOT="$1"
. "$REPO_ROOT/src/scripts/lib/step-runner.sh"
step_ok() {
  echo "body-ok"
  return 0
}
register_step "one" 1 "One" step_ok
register_step "two" 2 "Two" step_ok
run_all_steps
# WHY read here: the wave directory is removed by the EXIT trap when this script
# exits, so the exit files are read before that trap fires.
printf 'exits=%s,%s\n' "$(cat "$_wave_tmpdir/step-1.exit")" "$(cat "$_wave_tmpdir/step-2.exit")"
aggregate_results
EOF
  _out=$(PATH="$_shim_dir:$PATH" PARALLEL_JOBS=1 bash "$_shim_dir/driver.sh" "$REPO_ROOT" 2>&1) || _exit=$?
  rm -rf "$_shim_dir"
  if [ "$_exit" -eq 0 ] &&
    [[ "$_out" == *"exits=0,0"* ]] &&
    [[ "$_out" == *"all checks passed."* ]]; then
    assert_pass "a step records its exit status even when the deletion transport cannot move a FIFO"
  else
    assert_fail "run_step fifo-hostile rm" "exit=$_exit output=[$_out]"
  fi
}

echo "--- Dispatch ---"
test_run_all_steps_reports_not_applicable_and_passes
test_run_all_steps_fail_fast_reports_failed_step
test_run_step_survives_fifo_hostile_rm

echo "--- Argument parsing and shared helpers ---"
test_parse_args_help
test_parse_args_scoped
test_parse_args_positions
test_format_duration_s
test_step_now_ms_sub_second_precision
test_aggregate_results_parses_exit_files
test_run_all_steps_parallel_jobs_cap

echo "--- Nix lock tests (Phase 9) ---"
test_nix_lock_runs_command_and_returns_exit
test_nix_lock_recovers_stale
test_nix_lock_serializes

echo "--- nixpkgs pinning ---"
test_nucleus_pin_nixpkgs_exports_nix_path_when_prepinned

# ---- Wave cleanup ----

# _wave_cleanup_stale removes stale nucleus-step-runner-* dirs whose pid is dead.
# A failing rm must be reported naming the directory and must not abort cleanup.
test_wave_cleanup_stale_rm_failure_reports_and_continues() {
  local _out _exit=0 _shim_dir _real_rm _stale_dir _tmpdir
  _tmpdir="${TMPDIR:-/tmp}"
  _stale_dir="$(mktemp -d "${_tmpdir}/nucleus-step-runner-XXXXXX")"
  printf '%s\n' "99999999" >"$_stale_dir/pid"

  _shim_dir="$(mktemp -d)"
  _real_rm="$(command -v rm)"
  cat >"$_shim_dir/rm" <<EOF
#!/usr/bin/env bash
for _arg in "\$@"; do
  if [[ "\$_arg" == *nucleus-step-runner-* ]]; then
    echo "shim refusing \$_arg" >&2
    exit 1
  fi
done
exec "$_real_rm" "\$@"
EOF
  chmod +x "$_shim_dir/rm"

  _out=$(
    # shellcheck disable=SC2016 # reason: the quoted body is a script for bash -c, not text this shell expands
    PATH="$_shim_dir:$PATH" "$BASH" -c '
      set -euo pipefail
      . "$1"
      _wave_cleanup_stale
    ' _ "$STEP_RUNNER" 2>&1
  ) || _exit=$?

  "$_real_rm" -rf -- "$_stale_dir" "$_shim_dir"

  if [ "$_exit" -eq 0 ] &&
    [[ "$_out" == *"error"* ]] &&
    [[ "$_out" == *"$_stale_dir"* ]]; then
    assert_pass "wave cleanup reports stale-dir rm failure and continues"
  else
    assert_fail "wave cleanup stale rm failure" "exit=$_exit output=[$_out]"
  fi
}

# ---- Runner abort diagnostics ----

test_runner_abort_before_any_step_started_reports_diagnostic() {
  local _out _exit=0 _tmp _harness
  _tmp=$(mktemp)
  _harness=$(mktemp)
  cat >"$_harness" <<EOF
set -euo pipefail
REPO_ROOT="$REPO_ROOT"
. "$REPO_ROOT/src/scripts/lib/step-runner.sh"
# WHY: force a raw pre-launch failure; cache_file_lists is called before the
# work queue launches any step.
cache_file_lists() { false; }
register_step "never-runs" 1 "Never runs" true
run_all_steps
EOF
  bash "$_harness" >"$_tmp" 2>&1 || _exit=$?
  _out=$(cat "$_tmp")
  rm -f "$_tmp" "$_harness"
  if [ "$_exit" -ne 0 ] &&
    [[ "$_out" == *"error: runner aborted before any step started (exit "*")"* ]] &&
    [[ "$_out" == *"false"* ]] &&
    [[ "$_out" == *"cache_file_lists"* ]]; then
    assert_pass "runner abort before any step started prints diagnostic with exit and command"
  else
    assert_fail "runner abort before any step started prints diagnostic with exit and command" "exit=$_exit output=[$_out]"
  fi
}

test_runner_abort_diagnostic_silent_for_help() {
  local _out _exit=0
  _out=$(
    set +e
    . "$REPO_ROOT/src/scripts/lib/step-runner.sh"
    usage() { echo "usage: test"; }
    parse_args --help
  ) 2>&1 || _exit=$?
  if [ "$_exit" -eq 0 ] && [[ "$_out" != *"runner aborted before any step started"* ]]; then
    assert_pass "runner abort diagnostic is silent for --help"
  else
    assert_fail "runner abort diagnostic is silent for --help" "exit=$_exit output=[$_out]"
  fi
}

test_runner_abort_diagnostic_silent_for_list_steps() {
  local _out _exit=0
  _out=$(
    set +e
    . "$REPO_ROOT/src/scripts/lib/step-runner.sh"
    register_step "x" 1 "X" true
    printf '%s\n' "${_STEP_IDS[@]}"
  ) 2>&1 || _exit=$?
  if [ "$_exit" -eq 0 ] && [[ "$_out" == *"x"* ]] && [[ "$_out" != *"runner aborted before any step started"* ]]; then
    assert_pass "runner abort diagnostic is silent for --list-steps"
  else
    assert_fail "runner abort diagnostic is silent for --list-steps" "exit=$_exit output=[$_out]"
  fi
}

test_runner_abort_diagnostic_silent_for_normal_step_failure() {
  local _out _exit=0
  _out=$(
    set +e
    # shellcheck disable=SC2030,SC2031 # reason: PARALLEL_JOBS must be set in the subshell that sources step-runner; the change is scoped to that subshell
    export PARALLEL_JOBS=1
    . "$REPO_ROOT/src/scripts/lib/step-runner.sh"
    # shellcheck disable=SC2329 # reason: invoked indirectly via register_step function name
    step_fails() { return 7; }
    register_step "fails" 1 "Fails" step_fails
    run_all_steps
    aggregate_results
  ) 2>&1 || _exit=$?
  if [ "$_exit" -ne 0 ] && [[ "$_out" != *"runner aborted before any step started"* ]]; then
    assert_pass "runner abort diagnostic is silent when a step has started and failed normally"
  else
    assert_fail "runner abort diagnostic is silent when a step has started and failed normally" "exit=$_exit output=[$_out]"
  fi
}

echo "--- Wave cleanup ---"
test_wave_cleanup_stale_rm_failure_reports_and_continues

echo "--- Runner abort diagnostics ---"
test_runner_abort_before_any_step_started_reports_diagnostic
test_runner_abort_diagnostic_silent_for_help
test_runner_abort_diagnostic_silent_for_list_steps
test_runner_abort_diagnostic_silent_for_normal_step_failure

# ---- Tool manifests: per-step prerequisite declaration ----

test_register_step_tools_stores() {
  local result
  result=$(
    . "$REPO_ROOT/src/scripts/lib/step-runner.sh"
    register_step "lint" 1 "Lint" lint_func
    register_step "registry" 2 "Registry" registry_func
    register_step_tools "lint" "jq yq"
    echo "${_STEP_TOOLS[0]}|${_STEP_TOOLS[1]}"
  )
  if [ "$result" = "jq yq|" ]; then
    assert_pass "register_step_tools stores tools on the named step and leaves others empty"
  else
    assert_fail "register_step_tools stores tools" "Expected 'jq yq|', got: $result"
  fi
}

test_register_step_tools_unknown_id() {
  local result rc
  # WHY: the function exits the shell on an unknown id, so it needs its own
  # process; a subshell would otherwise abort the suite.
  set +e
  result=$({
    . "$REPO_ROOT/src/scripts/lib/step-runner.sh"
    register_step "lint" 1 "Lint" lint_func
    register_step_tools "no-such-step" "jq"
  } 2>&1)
  rc=$?
  set -e
  if [ "$rc" -ne 0 ] && echo "$result" | grep -q "unknown step id"; then
    assert_pass "register_step_tools rejects an unknown step id"
  else
    assert_fail "register_step_tools unknown id" "rc=$rc output=$result"
  fi
}

test_register_step_tools_default_empty() {
  local result
  result=$(
    . "$REPO_ROOT/src/scripts/lib/step-runner.sh"
    register_step "lint" 1 "Lint" lint_func
    echo "count=${#_STEP_TOOLS[@]} value='${_STEP_TOOLS[0]}'"
  )
  if [ "$result" = "count=1 value=''" ]; then
    assert_pass "register_step appends an empty tool declaration so indices stay aligned"
  else
    assert_fail "register_step tool default" "Expected \"count=1 value=''\", got: $result"
  fi
}

echo "--- Tool manifests ---"
test_register_step_tools_stores
test_register_step_tools_unknown_id
test_register_step_tools_default_empty

finish_tests
