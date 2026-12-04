#!/usr/bin/env bash
# Configure input method settings and refresh TISwitcher.
# Replaces the input-config inline activation block.
#
# Usage: configure-input-config
set -euo pipefail

SCRIPT_DIR="$(CDPATH='' cd -- "$(dirname -- "${BASH_SOURCE[0]:-$0}")" && pwd -P)"
# shellcheck source=../../../scripts/lib/lib.sh
. "$SCRIPT_DIR/../../../scripts/lib/lib.sh"
. "$SCRIPT_DIR/../../../scripts/lib/macos-launch-services.sh"

# Source: symbolic hotkey values are persisted in
# com.apple.symbolichotkeys/AppleSymbolicHotKeys via defaults(1).
# 60 = previous input source (⌃Space), 61 = next input source (⌃⌥Space),
# 176 = emoji picker (⌃⌘Space). Keep 64/65 disabled in macos-disable-spotlight.sh.
#
# WHY plutil, not python: Home Manager activation does not inherit the login
# PATH, so only /usr/bin survives there and /usr/bin/python3 needs Command Line
# Tools. plutil and defaults ship with macOS itself.
#
# NUCLEUS_HOTKEY_PLIST  operate on this plist instead of the live domain
# NUCLEUS_HOTKEY_TMPDIR scratch directory (default: a fresh mktemp -d)
enable_symbolic_hotkey() {
  local hotkey="$1"
  local default_entry="$2"
  local work="${NUCLEUS_HOTKEY_TMPDIR:-}" cleanup=false

  if [ -z "$work" ]; then
    work="$(/usr/bin/mktemp -d)"
    cleanup=true
  fi

  local plist="${NUCLEUS_HOTKEY_PLIST:-}" entry="$work/entry-$hotkey.plist"

  if [ -z "$plist" ]; then
    plist="$work/full.plist"
    if ! /usr/bin/defaults export com.apple.symbolichotkeys - >"$plist"; then
      if $cleanup; then /bin/rm -rf -- "$work"; fi
      die "failed to read symbolic hotkey $hotkey."
    fi
  fi

  local default_plist="$work/default-$hotkey.plist" value_plist="$work/value-$hotkey.plist"
  printf '%s\n' \
    '<?xml version="1.0" encoding="UTF-8"?>' \
    '<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">' \
    '<plist version="1.0">' \
    "$default_entry" \
    '</plist>' >"$default_plist"
  if /usr/bin/plutil -extract value xml1 -o "$value_plist" "$default_plist" 2>/dev/null; then
    :
  else
    /usr/bin/plutil -extract . xml1 -o "$value_plist" "$default_plist"
  fi

  if ! /usr/bin/plutil -extract "AppleSymbolicHotKeys.$hotkey" xml1 -o "$entry" "$plist" 2>/dev/null; then
    # WHY: symbolic hot-key entries are only consumed for enabled/value; seeding other fields would invent state.
    /usr/bin/plutil -create xml1 "$entry"
    /usr/bin/plutil -insert enabled -bool YES "$entry"
    /usr/bin/plutil -insert value -xml "$(/bin/cat "$value_plist")" "$entry"
  elif ! /usr/bin/plutil -extract value raw "$entry" >/dev/null 2>&1; then
    /usr/bin/plutil -insert value -xml "$(/bin/cat "$value_plist")" "$entry"
    /usr/bin/plutil -replace enabled -bool YES "$entry"
  else
    /usr/bin/plutil -replace enabled -bool YES "$entry"
  fi

  local write_target="com.apple.symbolichotkeys"
  if [ -n "${NUCLEUS_HOTKEY_PLIST:-}" ]; then
    write_target="$plist"
  fi
  if ! /usr/bin/defaults write "$write_target" AppleSymbolicHotKeys \
    -dict-add "$hotkey" "$(/bin/cat "$entry")"; then
    if $cleanup; then /bin/rm -rf -- "$work"; fi
    die "failed to enable symbolic hotkey $hotkey."
  fi

  if $cleanup; then /bin/rm -rf -- "$work"; fi
}

# Defaults from /System/Library/User Template/English.lproj/Library/Preferences/com.apple.symbolichotkeys.plist
# 176 default is not present in that template; use the standard emoji-picker value observed on macOS.
if [[ "${BASH_SOURCE[0]:-$0}" == "$0" ]]; then
  enable_symbolic_hotkey 60 '<dict><key>enabled</key><false/><key>value</key><dict><key>parameters</key><array><integer>32</integer><integer>49</integer><integer>262144</integer></array><key>type</key><string>standard</string></dict></dict>'
  enable_symbolic_hotkey 61 '<dict><key>enabled</key><false/><key>value</key><dict><key>parameters</key><array><integer>32</integer><integer>49</integer><integer>786432</integer></array><key>type</key><string>standard</string></dict></dict>'
  enable_symbolic_hotkey 176 '<dict><key>enabled</key><false/><key>value</key><dict><key>parameters</key><array><integer>32</integer><integer>55</integer><integer>1048600</integer></array><key>type</key><string>SAE1.0</string></dict></dict>'

  if ! /System/Library/PrivateFrameworks/SystemAdministration.framework/Resources/activateSettings -u; then
    die "activateSettings -u failed; input settings may apply on next login."
  fi

  refresh_tiswitcher
fi
