#!/usr/bin/env bash
# Shell tests asserting activation scripts hard-error on convergence failure.
# Activation scripts must abort (non-zero exit) when a required convergence op
# fails, no silent error, no warning replacing an error.
#
# Run with: bash tests/scripts/activation-hard-error-tests.sh
set -euo pipefail

SCRIPT_DIR="$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd -P)"
# shellcheck source=./test-lib.sh
. "$SCRIPT_DIR/test-lib.sh"

REPO_ROOT="$(CDPATH='' cd -- "$SCRIPT_DIR/../.." && pwd)"

# Run a command with its combined output captured to a file; the caller reads the
# exit status from the list status. Needed because run_capture_rc discards output,
# and the verify action is asserted on both its status and its F1 error line.
run_capture_output() {
  local out_file="$1"
  shift
  "$@" >"$out_file" 2>&1
}

# Run one `nucleus utils symlinks` verb through the Python owner, so the suite
# exercises the same entry point activation calls.
# shellcheck disable=SC2329 # reason: invoked indirectly through run_capture_output
run_symlinks() {
  PYTHONPATH="$REPO_ROOT/src" python -c '
import sys

from nucleus_utils import symlinks

raise SystemExit(symlinks.run(tuple(sys.argv[1:])))
' "$@"
}

test_managed_symlink_verify() {
  local tmp json rc out_file
  tmp="$(mktemp -d)"
  : >"$tmp/present.txt"
  ln -s "$tmp/present.txt" "$tmp/present-link"

  json="[{\"path\":\"$tmp/present.txt\"},{\"path\":\"$tmp/present-link\"}]"
  rc=0
  run_capture_output "$tmp/present.out" run_symlinks manage verify home.nix "$json" || rc=$?
  if [ "$rc" -eq 0 ]; then
    assert_pass "the manage verb accepts present paths and links"
  else
    assert_fail "the manage verb accepts present paths and links" "rc=$rc output=[$(cat "$tmp/present.out")]"
  fi

  json="[{\"path\":\"$tmp/absent\"}]"
  rc=0
  run_capture_output "$tmp/absent.out" run_symlinks manage verify home.nix "$json" || rc=$?
  if [ "$rc" -ne 0 ] && grep -q "error:" "$tmp/absent.out"; then
    assert_pass "the manage verb hard-errors on an absent path"
  else
    assert_fail "the manage verb hard-errors on an absent path" "rc=$rc output=[$(cat "$tmp/absent.out")]"
  fi

  ln -s "$tmp/gone" "$tmp/dangling"
  json="[{\"path\":\"$tmp/dangling\"}]"
  rc=0
  run_capture_output "$tmp/dangling.out" run_symlinks manage verify home.nix "$json" || rc=$?
  if [ "$rc" -ne 0 ] && grep -q "is dangling" "$tmp/dangling.out"; then
    assert_pass "the manage verb hard-errors on a dangling symlink"
  else
    assert_fail "the manage verb hard-errors on a dangling symlink" "rc=$rc output=[$(cat "$tmp/dangling.out")]"
  fi

  rc=0
  run_capture_output "$tmp/unknown.out" run_symlinks manage bogus home.nix '[]' || rc=$?
  if [ "$rc" -ne 0 ] && grep -q "unknown action" "$tmp/unknown.out"; then
    assert_pass "the manage verb rejects an unknown action"
  else
    assert_fail "the manage verb rejects an unknown action" "rc=$rc output=[$(cat "$tmp/unknown.out")]"
  fi

  rm -rf "$tmp"
}

test_activation_wrappers_invoke_repo_cli_via_bash() {
  local mac_autostart="$REPO_ROOT/src/hosts/MacBook/scripts/macos-configure-app-autostart.sh"
  local nix_autostart_step="$REPO_ROOT/src/nucleus_nixos/app_autostart.py"

  # macOS autostart is a handover: the shell names the python owner and no longer
  # shells out to a repo CLI of its own.
  if grep -Fq 'nucleus_integrations.autostart' "$mac_autostart"; then
    assert_pass "macOS autostart wrapper hands over to the python owner"
  else
    assert_fail "macOS autostart wrapper hands over to the python owner" 'missing nucleus_integrations.autostart'
  fi

  if grep -Fq 'nucleus_integrations' "$nix_autostart_step"; then
    assert_pass "NixOS autostart step calls the python owner"
  else
    assert_fail "NixOS autostart step calls the python owner" 'missing nucleus_integrations'
  fi
}

test_managed_symlink_verify
test_activation_wrappers_invoke_repo_cli_via_bash
finish_tests
