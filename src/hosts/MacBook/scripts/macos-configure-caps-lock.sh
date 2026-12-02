#!/usr/bin/env bash
# Apply the Caps Lock RomanSwitch state to the console user's GUI session.
# WHY: nix-darwin writes NSGlobalDomain.TISRomanSwitchState declaratively, but
# already-running processes keep the cached HIToolbox state until logout.
# Measured on macOS 26 (Darwin 25): TISSetRomanSwitchState exists as a private
# HIToolbox symbol, but it only updates the calling process; fresh processes read
# the default correctly; and launchctl kickstart -k of com.apple.imklaunchagent,
# com.apple.TextInputMenuAgent, and com.apple.TextInputSwitcher fails with
# "Operation not permitted while System Integrity Protection is engaged".
# This helper calls TISSetRomanSwitchState in the console user's GUI session so
# the setting is applied through the private HIToolbox path autostart uses, while
# the declarative default remains the source of truth for new processes and the
# next login.

set -euo pipefail

SCRIPT_DIR="$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd -P)"
# shellcheck source=../../../scripts/lib/macos-console-user.sh
. "$SCRIPT_DIR/../../../scripts/lib/macos-console-user.sh"
# shellcheck source=../../../scripts/lib/lib.sh
. "$SCRIPT_DIR/../../../scripts/lib/lib.sh"

_caps_lock_state="${1:-0}"

case "$_caps_lock_state" in
0 | 1) ;;
*)
  die -l caps-lock "expected Caps Lock RomanSwitch state 0 or 1, got '$_caps_lock_state'."
  ;;
esac

if ! _nucleus_resolve_console_user; then
  say -l caps-lock "no active non-root console user; skipping Caps Lock hot-apply."
  exit 0
fi

_caps_lock_py='import ctypes, sys
state = bool(int(sys.argv[1]))
hb = ctypes.CDLL("/System/Library/Frameworks/Carbon.framework/Versions/A/Frameworks/HIToolbox.framework/HIToolbox")
setter = hb.TISSetRomanSwitchState
setter.restype = None
setter.argtypes = [ctypes.c_bool]
setter(state)
is_enabled = hb.TISIsRomanSwitchEnabled
is_enabled.restype = ctypes.c_bool
print(int(is_enabled()))'

_caps_lock_out="$(
  /bin/launchctl asuser "$_nucleus_console_uid" \
    /usr/bin/sudo -H -u "$_nucleus_console_user" \
    /usr/bin/python3 -c "$_caps_lock_py" "$_caps_lock_state" 2>&1
)" || die -l caps-lock "failed to apply Caps Lock RomanSwitch state ${_caps_lock_state} for user '${_nucleus_console_user}': ${_caps_lock_out}"

case "$_caps_lock_out" in
"$_caps_lock_state")
  say -l caps-lock "applied Caps Lock RomanSwitch state ${_caps_lock_state} for user '${_nucleus_console_user}'."
  ;;
*)
  die -l caps-lock "Caps Lock RomanSwitch state probe returned '${_caps_lock_out}' for user '${_nucleus_console_user}', expected '${_caps_lock_state}'."
  ;;
esac
