#!/usr/bin/env bash
# Tests for the Caps Lock RomanSwitch hot-apply helper in
# src/hosts/MacBook/scripts/macos-configure-caps-lock.sh.
#
# The helper calls the private HIToolbox TISSetRomanSwitchState path in the
# console user's GUI session. End-to-end execution needs a GUI session and the
# launchctl asuser path, so this test covers structure, argument validation,
# and activation wiring.

set -euo pipefail

SCRIPT_DIR="$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd -P)"
# shellcheck source=./test-lib.sh
. "$SCRIPT_DIR/test-lib.sh"

CAPS_LOCK_SCRIPT="$SCRIPT_DIR/../../src/hosts/MacBook/scripts/macos-configure-caps-lock.sh"
ACTIVATION_NIX="$SCRIPT_DIR/../../src/hosts/MacBook/activation.nix"
DEFAULTS_NIX="$SCRIPT_DIR/../../src/hosts/MacBook/defaults.nix"
MANUAL_MD="$SCRIPT_DIR/../../src/hosts/MacBook/MANUAL.md"

test_caps_lock_script_exists_and_is_executable() {
  if [ -x "$CAPS_LOCK_SCRIPT" ]; then
    assert_pass "caps lock helper exists and is executable"
  else
    assert_fail "caps lock helper exists and is executable" "missing or not executable: $CAPS_LOCK_SCRIPT"
  fi
}

test_caps_lock_script_syntax() {
  if bash -n "$CAPS_LOCK_SCRIPT"; then
    assert_pass "caps lock helper has valid bash syntax"
  else
    assert_fail "caps lock helper has valid bash syntax" "bash -n failed"
  fi
}

test_caps_lock_script_shellcheck() {
  if command -v shellcheck >/dev/null 2>&1; then
    if shellcheck -x -P "$SCRIPT_DIR/../../src/hosts/MacBook/scripts" -P "$SCRIPT_DIR/../.." "$CAPS_LOCK_SCRIPT"; then
      assert_pass "caps lock helper passes shellcheck"
    else
      assert_fail "caps lock helper passes shellcheck" "shellcheck reported issues"
    fi
  else
    assert_pass "caps lock helper passes shellcheck (skipped: shellcheck not available)"
  fi
}

test_caps_lock_script_rejects_invalid_state() {
  local output rc
  output=""
  rc=0
  output="$(bash "$CAPS_LOCK_SCRIPT" 2 2>&1)" || rc=$?
  if [ "$rc" -ne 0 ] && printf '%s' "$output" | grep -Fq "expected Caps Lock RomanSwitch state 0 or 1, got '2'"; then
    assert_pass "caps lock helper rejects invalid state"
  else
    assert_fail "caps lock helper rejects invalid state" "rc=$rc output=$output"
  fi
}

test_caps_lock_script_calls_private_hitoolbox_setter() {
  if grep -Fq 'TISSetRomanSwitchState' "$CAPS_LOCK_SCRIPT" &&
    grep -Fq 'HIToolbox.framework' "$CAPS_LOCK_SCRIPT"; then
    assert_pass "caps lock helper calls the private HIToolbox setter"
  else
    assert_fail "caps lock helper calls the private HIToolbox setter" "missing TISSetRomanSwitchState or HIToolbox path"
  fi
}

test_activation_wires_caps_lock_helper() {
  if grep -Fq 'macos-configure-caps-lock.sh' "$ACTIVATION_NIX" &&
    grep -Fq 'TISRomanSwitchState' "$ACTIVATION_NIX"; then
    assert_pass "activation wires caps lock helper"
  else
    assert_fail "activation wires caps lock helper" "missing caps lock helper wiring in activation.nix"
  fi
}

test_defaults_declare_tis_roman_switch_state() {
  if grep -Fq 'TISRomanSwitchState = 0;' "$DEFAULTS_NIX"; then
    assert_pass "defaults declare TISRomanSwitchState = 0"
  else
    assert_fail "defaults declare TISRomanSwitchState = 0" "missing TISRomanSwitchState = 0 in defaults.nix"
  fi
}

test_manual_documents_caps_lock_hot_apply() {
  if grep -Fq 'macos-configure-caps-lock.sh' "$MANUAL_MD" &&
    grep -Fq 'TISSetRomanSwitchState' "$MANUAL_MD"; then
    assert_pass "MANUAL.md documents caps lock hot-apply"
  else
    assert_fail "MANUAL.md documents caps lock hot-apply" "missing caps lock hot-apply documentation in MANUAL.md"
  fi
}

test_caps_lock_script_exists_and_is_executable
test_caps_lock_script_syntax
test_caps_lock_script_shellcheck
test_caps_lock_script_rejects_invalid_state
test_caps_lock_script_calls_private_hitoolbox_setter
test_activation_wires_caps_lock_helper
test_defaults_declare_tis_roman_switch_state
test_manual_documents_caps_lock_hot_apply

finish_tests
