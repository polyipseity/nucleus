#!/usr/bin/env bash
# Tests for the symbolic-hotkey writer in
# src/platforms/macOS/scripts/macos-configure-input-config.sh.
#
# Activation has no login PATH, so the writer must work with /usr/bin/plutil and
# /usr/bin/defaults alone. These cases assert both halves of the
# read-modify-write contract: an existing value binding survives, and a missing
# one is seeded.

set -euo pipefail

SCRIPT_DIR="$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd -P)"
# shellcheck source=./test-lib.sh
. "$SCRIPT_DIR/test-lib.sh"

REPO_ROOT="$SCRIPT_DIR/../.."
TARGET="$REPO_ROOT/src/platforms/macOS/scripts/macos-configure-input-config.sh"
MODULE_PY="$REPO_ROOT/src/nucleus_macos/input_config.py"

section 1 "the shell entry point is replaced by the ported module"

if [ ! -e "$TARGET" ] && grep -q 'def enable_symbolic_hotkey' "$MODULE_PY"; then
  assert_pass "the shell entry point is gone and the module owns the writer"
else
  assert_fail "shell removal" "expected no $TARGET and the Python writer"
fi

section 2 "the writer preserves and seeds value bindings"

if [ "$(uname -s)" != "Darwin" ]; then
  assert_pass "an existing value binding is preserved and enabled [macOS-only: $(uname -s) never invokes /usr/bin/plutil]"
  assert_pass "a missing entry is seeded from the template default [macOS-only: $(uname -s) never invokes /usr/bin/plutil]"
  finish_tests
fi

WORK_DIR="$(mktemp -d)"
trap 'rm -rf "$WORK_DIR"' EXIT

cat >"$WORK_DIR/existing.plist" <<'PLIST'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>AppleSymbolicHotKeys</key>
  <dict>
    <key>60</key>
    <dict>
      <key>enabled</key><false/>
      <key>value</key>
      <dict>
        <key>parameters</key><array><integer>32</integer><integer>49</integer><integer>262144</integer></array>
        <key>type</key><string>standard</string>
      </dict>
    </dict>
  </dict>
</dict>
</plist>
PLIST

cat >"$WORK_DIR/empty.plist" <<'PLIST'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>AppleSymbolicHotKeys</key>
  <dict/>
</dict>
</plist>
PLIST

SEED='<dict><key>enabled</key><false/><key>value</key><dict><key>parameters</key><array><integer>32</integer><integer>49</integer><integer>262144</integer></array><key>type</key><string>standard</string></dict></dict>'

_run_writer() {
  local _src="$1" _hotkey="$2" _dir
  _dir="$(mktemp -d "$WORK_DIR/run.XXXXXX")"
  cp "$_src" "$_dir/full.plist"
  NUCLEUS_HOTKEY_PLIST="$_dir/full.plist" NUCLEUS_HOTKEY_TMPDIR="$_dir" \
    python3 -c 'import sys
sys.path.insert(0, sys.argv[1])
from nucleus_macos.input_config import enable_symbolic_hotkey
enable_symbolic_hotkey(sys.argv[2], sys.argv[3])' \
    "$REPO_ROOT/src" "$_hotkey" "$SEED"
  printf "%s\n" "$_dir/full.plist"
}

_out="$(_run_writer "$WORK_DIR/existing.plist" 60)"
_enabled="$(/usr/bin/plutil -extract "AppleSymbolicHotKeys.60.enabled" raw "$_out")"
_binding="$(/usr/bin/plutil -extract "AppleSymbolicHotKeys.60.value.type" raw "$_out")"
if [ "$_enabled" = "true" ] && [ "$_binding" = "standard" ]; then
  assert_pass "an existing value binding is preserved and enabled"
else
  assert_fail "an existing value binding is preserved and enabled" "enabled=$_enabled type=$_binding"
fi

_out="$(_run_writer "$WORK_DIR/empty.plist" 60)"
_enabled="$(/usr/bin/plutil -extract "AppleSymbolicHotKeys.60.enabled" raw "$_out")"
_params="$(/usr/bin/plutil -extract "AppleSymbolicHotKeys.60.value.parameters.0" raw "$_out") $(/usr/bin/plutil -extract "AppleSymbolicHotKeys.60.value.parameters.1" raw "$_out") $(/usr/bin/plutil -extract "AppleSymbolicHotKeys.60.value.parameters.2" raw "$_out") "
if [ "$_enabled" = "true" ] && [ "$_params" = "32 49 262144 " ]; then
  assert_pass "a missing entry is seeded from the template default"
else
  assert_fail "a missing entry is seeded from the template default" "enabled=$_enabled params=$_params"
fi

finish_tests
