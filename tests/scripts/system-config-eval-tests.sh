#!/usr/bin/env bash
# Tests for the system-config-eval step registration and its sops overrides.

set -euo pipefail

SCRIPT_DIR="$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd -P)"
# shellcheck source=./test-lib.sh
. "$SCRIPT_DIR/test-lib.sh"

STEP="$SCRIPT_DIR/../../src/scripts/tests/test-steps/04-system-config-eval.sh"
RUNNER="$SCRIPT_DIR/../../src/scripts/lib/step-runner.sh"

section 1 "the multiplier is unscoped 2.0x"

if grep -qF 'any any sops-machine-key 2.0' "$STEP" &&
  ! grep -qE 'sops-machine-key 2\.0 (darwin|linux|posix|windows)' "$STEP"; then
  assert_pass "system-config-eval registers an unscoped 2.0 multiplier"
else
  assert_fail "system-config-eval registers an unscoped 2.0 multiplier" "$(grep 'register_step' "$STEP")"
fi

section 2 "the effective timeout is 1200s on both POSIX hosts"

_darwin="$(
  # shellcheck source=../../src/scripts/lib/step-runner.sh
  . "$RUNNER"
  _step_effective_timeout_seconds 600 2.0 any darwin
)"
_linux="$(
  # shellcheck source=../../src/scripts/lib/step-runner.sh
  . "$RUNNER"
  _step_effective_timeout_seconds 600 2.0 any linux
)"
if [ "$_darwin" = "1200" ] && [ "$_linux" = "1200" ]; then
  assert_pass "the multiplier applies on both POSIX hosts"
else
  assert_fail "the multiplier applies on both POSIX hosts" "darwin=$_darwin linux=$_linux"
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
# forked, so a call inside run_system_config_eval would always run too late.
_top_level_call="$(grep -nE '^_provision_ci_sops_material' "$STEP" | grep -v '()' || true)"
_fn_def_line="$(grep -nE '^run_system_config_eval\(\)' "$STEP" | cut -d: -f1)"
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

section 6 "step 5 covers a cold macOS run"

STEP5="$SCRIPT_DIR/../../src/scripts/tests/test-steps/05-script-and-framework-tests.sh"
if grep -qF 'run_script_and_framework_tests any any none 3.0' "$STEP5" &&
  ! grep -qE 'run_script_and_framework_tests any any none 3\.0 (darwin|linux|posix|windows)' "$STEP5"; then
  _s5="$(
    # shellcheck source=../../src/scripts/lib/step-runner.sh
    . "$RUNNER"
    _step_effective_timeout_seconds 600 3.0 any darwin
  )"
  if [ "$_s5" = "1800" ]; then
    assert_pass "script-and-framework-tests gets 1800s on macOS"
  else
    assert_fail "script-and-framework-tests gets 1800s on macOS" "effective=$_s5"
  fi
else
  assert_fail "script-and-framework-tests registers an unscoped 3.0 multiplier" "$(grep 'register_step' "$STEP5")"
fi

section 7 "the step evaluates and dry-runs per target"

if grep -qF 'nix eval --raw' "$STEP" && grep -qF '.drvPath' "$STEP"; then
  assert_pass "the step evaluates drvPath per target"
else
  assert_fail "the step evaluates drvPath per target" "missing nix eval --raw .drvPath"
fi
if grep -qF 'nix build --dry-run' "$STEP"; then
  assert_pass "the step dry-runs the derivation graph per target"
else
  assert_fail "the step dry-runs the derivation graph per target" "missing nix build --dry-run"
fi
if grep -qF 'darwinConfigurations.MacBook.system' "$STEP" &&
  grep -qF 'nixosConfigurations.NixOS.config.system.build.toplevel' "$STEP" &&
  grep -qF 'activationPackage' "$STEP"; then
  assert_pass "the step covers MacBook, NixOS toplevel, and NixOS HM activationPackage targets"
else
  assert_fail "the step covers MacBook, NixOS toplevel, and NixOS HM activationPackage targets" "missing expected target attrs"
fi
if awk '/^  NixOS\)/,/^  \*\)/ {print}' "$STEP" | grep -qF 'nixosConfigurations.NixOS.config.system.build.toplevel' &&
  awk '/^  NixOS\)/,/^  \*\)/ {print}' "$STEP" | grep -qF 'activationPackage'; then
  assert_pass "the NixOS branch checks both toplevel and activationPackage"
else
  assert_fail "the NixOS branch checks both toplevel and activationPackage" "NixOS branch missing one of the required targets"
fi

section 8 "the step records toplevel coverage and Windows CI boundary"

if grep -qF '67.2 GiB' "$STEP" && grep -qF '54.0 GiB' "$STEP" && grep -qF '22,940' "$STEP" && grep -qF '19,517' "$STEP"; then
  assert_pass "the step records the toplevel-vs-activationPackage measurement"
else
  assert_fail "the step records the toplevel-vs-activationPackage measurement" "missing measured closure sizes"
fi
if grep -qi 'windows' "$STEP" && grep -qF 'winget-packages.json' "$STEP"; then
  assert_pass "the step documents the Windows CI coverage boundary"
else
  assert_fail "the step documents the Windows CI coverage boundary" "missing Windows coverage note"
fi

section 9 "the step names every target it checks"

if grep -qF 'system-config-eval: checking' "$STEP" && grep -qF 'system-config-eval: ok' "$STEP"; then
  assert_pass "the step emits per-target check and ok messages"
else
  assert_fail "the step emits per-target check and ok messages" "missing per-target output lines"
fi

finish_tests
