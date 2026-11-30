#!/usr/bin/env bash
# Configure input method settings and refresh TISwitcher.
# Replaces the input-config inline activation block.
#
# Usage: configure-input-config
set -euo pipefail

SCRIPT_DIR="$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd -P)"
# shellcheck source=../../../scripts/lib/lib.sh
. "$SCRIPT_DIR/../../../scripts/lib/lib.sh"
. "$SCRIPT_DIR/../../../scripts/lib/macos-launch-services.sh"

# Source: symbolic hotkey values are persisted in
# com.apple.symbolichotkeys/AppleSymbolicHotKeys via defaults(1).
# 60 = previous input source (⌃Space), 61 = next input source (⌃⌥Space),
# 176 = emoji picker (⌃⌘Space). Keep 64/65 disabled in macos-disable-spotlight.sh.
#
# WHY read-modify-write: -dict-add replaces the whole hotkey entry. Writing
# only {enabled=true} drops the value/parameters binding, which leaves the
# hotkey enabled but unbound. Preserve the existing value when present; seed
# the system-template default when the entry is missing or has no value.
enable_symbolic_hotkey() {
  local hotkey="$1"
  local default_entry="$2"
  local entry

  entry="$(
    python3 -c '
import plistlib, subprocess, sys
hotkey, default_xml = sys.argv[1], sys.argv[2]
p = subprocess.run(["/usr/bin/defaults", "export", "com.apple.symbolichotkeys", "-"], capture_output=True)
entry = {}
if p.returncode == 0:
    try:
        d = plistlib.loads(p.stdout)
        entry = dict(d.get("AppleSymbolicHotKeys", {}).get(hotkey, {}))
    except Exception:
        entry = {}
if "value" not in entry:
    try:
        payload = default_xml.encode()
        if not payload.lstrip().startswith(b"<?xml"):
            payload = b"<?xml version=\"1.0\" encoding=\"UTF-8\"?><plist version=\"1.0\">" + payload + b"</plist>"
        entry = dict(plistlib.loads(payload))
    except Exception:
        entry = {}
entry["enabled"] = True
sys.stdout.buffer.write(plistlib.dumps(entry, fmt=plistlib.FMT_XML))
' "$hotkey" "$default_entry"
  )" || die "failed to read symbolic hotkey $hotkey."

  if ! /usr/bin/defaults write com.apple.symbolichotkeys AppleSymbolicHotKeys -dict-add "$hotkey" "$entry"; then
    die "failed to enable symbolic hotkey $hotkey."
  fi
}

# Defaults from /System/Library/User Template/English.lproj/Library/Preferences/com.apple.symbolichotkeys.plist
# 176 default is not present in that template; use the standard emoji-picker value observed on macOS.
enable_symbolic_hotkey 60 '<dict><key>enabled</key><false/><key>value</key><dict><key>parameters</key><array><integer>32</integer><integer>49</integer><integer>262144</integer></array><key>type</key><string>standard</string></dict></dict>'
enable_symbolic_hotkey 61 '<dict><key>enabled</key><false/><key>value</key><dict><key>parameters</key><array><integer>32</integer><integer>49</integer><integer>786432</integer></array><key>type</key><string>standard</string></dict></dict>'
enable_symbolic_hotkey 176 '<dict><key>enabled</key><false/><key>value</key><dict><key>parameters</key><array><integer>32</integer><integer>55</integer><integer>1048600</integer></array><key>type</key><string>SAE1.0</string></dict></dict>'

if ! /System/Library/PrivateFrameworks/SystemAdministration.framework/Resources/activateSettings -u; then
  die "activateSettings -u failed; input settings may apply on next login."
fi

refresh_tiswitcher
