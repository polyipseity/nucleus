#!/usr/bin/env bash
# Tests for the system-config-build step registration and its sops overrides.

set -euo pipefail

SCRIPT_DIR="$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd -P)"
# shellcheck source=./test-lib.sh
. "$SCRIPT_DIR/test-lib.sh"

STEP="$SCRIPT_DIR/../../src/scripts/tests/test-steps/04-system-config-build.sh"
RUNNER="$SCRIPT_DIR/../../src/scripts/lib/step-runner.sh"

section 1 "the macOS bound is 2.0x the base"

if grep -qF 'any any sops-machine-key 2.0 darwin' "$STEP"; then
  assert_pass "system-config-build registers the 2.0 darwin multiplier"
else
  assert_fail "system-config-build registers the 2.0 darwin multiplier" "$(grep 'register_step' "$STEP")"
fi

section 2 "the effective darwin timeout is 1200s and linux stays 600s"

_darwin="$(
  # shellcheck source=../../src/scripts/lib/step-runner.sh
  . "$RUNNER"
  _step_effective_timeout_seconds 600 2.0 darwin darwin
)"
_linux="$(
  # shellcheck source=../../src/scripts/lib/step-runner.sh
  . "$RUNNER"
  _step_effective_timeout_seconds 600 2.0 darwin linux
)"
if [ "$_darwin" = "1200" ] && [ "$_linux" = "600" ]; then
  assert_pass "the multiplier applies on darwin only"
else
  assert_fail "the multiplier applies on darwin only" "darwin=$_darwin linux=$_linux"
fi

section 3 "the sops check honors NUCLEUS_SOPS_NIX_FILE"

if grep -qF 'NUCLEUS_SOPS_NIX_FILE' "$STEP"; then
  assert_pass "the step reads NUCLEUS_SOPS_NIX_FILE"
else
  assert_fail "the step reads NUCLEUS_SOPS_NIX_FILE" "no override in $STEP"
fi

section 4 "the CI provisioning block is present and ordered before dispatch"

if grep -qF '_provision_ci_sops_material' "$STEP"; then
  assert_pass "the step declares a CI provisioning function"
else
  assert_fail "the step declares a CI provisioning function" "no _provision_ci_sops_material in $STEP"
fi

# The prerequisite gate resolves the key path in the parent before any step is
# forked, so a call inside run_system_config_build would always run too late.
_top_level_call="$(grep -nE '^_provision_ci_sops_material' "$STEP" | grep -v '()' || true)"
_fn_def_line="$(grep -nE '^run_system_config_build\(\)' "$STEP" | cut -d: -f1)"
if [ -n "$_top_level_call" ] && [ -n "$_fn_def_line" ]; then
  _call_line="$(printf '%s\n' "$_top_level_call" | cut -d: -f1)"
  if [ "$_call_line" -lt "$_fn_def_line" ]; then
    assert_pass "the provisioning call runs at file top level, before the step function is defined"
  else
    assert_fail "the provisioning call runs at file top level" "call at line $_call_line, after the definition at $_fn_def_line"
  fi
else
  assert_fail "the provisioning call runs at file top level" "call='$_top_level_call' def='$_fn_def_line'"
fi

# A call nested inside the step body is the bug this task exists to avoid.
if grep -nE '^[[:space:]]+_provision_ci_sops_material' "$STEP" >/tmp/t5-nested.log; then
  assert_fail "the provisioning call is not nested inside a function" "$(cat /tmp/t5-nested.log)"
else
  assert_pass "the provisioning call is not nested inside a function"
fi

section 5 "CI provisioning is opt-in on the CI variable only"

_guard_dir="$(mktemp -d)"
trap 'rm -rf "$_guard_dir"' EXIT
if CI="" TMPDIR="$_guard_dir" bash -c '
  . "$1"
  nucleus_machine_age_key_path() { printf "%s\n" "$2/missing.txt"; }
  NUCLEUS_MACHINE_AGE_KEY_FILE=""
  CI=""
  _provision_ci_sops_material "$2"
' _ "$STEP" "$_guard_dir" >/tmp/t5-guard.log 2>&1; then
  if [ ! -e "$_guard_dir/nucleus-ci-sops/machine.txt" ]; then
    assert_pass "no key is generated outside CI"
  else
    assert_fail "no key is generated outside CI" "a key appeared under $_guard_dir"
  fi
else
  assert_fail "no key is generated outside CI" "$(cat /tmp/t5-guard.log)"
fi

finish_tests
