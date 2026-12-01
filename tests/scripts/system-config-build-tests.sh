#!/usr/bin/env bash
# Tests for the system-config-build step registration and its sops overrides.

set -euo pipefail

SCRIPT_DIR="$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd -P)"
# shellcheck source=./test-lib.sh
. "$SCRIPT_DIR/test-lib.sh"

STEP="$SCRIPT_DIR/../../src/scripts/tests/test-steps/04-system-config-build.sh"
RUNNER="$SCRIPT_DIR/../../src/scripts/lib/step-runner.sh"

section 1 "the macOS bound is 1.5x the base"

if grep -qF 'any any sops-machine-key 1.5 darwin' "$STEP"; then
  assert_pass "system-config-build registers the 1.5 darwin multiplier"
else
  assert_fail "system-config-build registers the 1.5 darwin multiplier" "$(grep 'register_step' "$STEP")"
fi

section 2 "the effective darwin timeout is 900s and linux stays 600s"

_darwin="$(
  # shellcheck source=../../src/scripts/lib/step-runner.sh
  . "$RUNNER"
  _step_effective_timeout_seconds 600 1.5 darwin darwin
)"
_linux="$(
  # shellcheck source=../../src/scripts/lib/step-runner.sh
  . "$RUNNER"
  _step_effective_timeout_seconds 600 1.5 darwin linux
)"
if [ "$_darwin" = "900" ] && [ "$_linux" = "600" ]; then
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

finish_tests
