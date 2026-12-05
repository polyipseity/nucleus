#!/usr/bin/env bash
# Disable Spotlight so Cmd+Space can be reused by alternate launchers such as
# Raycast. Four layers, each covering a vector on its own: disable hotkeys
# 64/65 as the console user, force the hotkey reload with activateSettings -u,
# disable indexing with mdutil, and clear the stale /.Spotlight-V100 cache.
# Hotkey 61 (select next input source) is enabled by the input-config
# activation step; it is not a Spotlight hotkey.
#
# WHY root system activation rather than user activation: mdutil and launchctl
# service control are privileged.

SCRIPT_DIR="$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd -P)"
# shellcheck source=../../../scripts/lib/macos-console-user.sh
. "$SCRIPT_DIR/../../../scripts/lib/macos-console-user.sh"
# shellcheck source=../../../scripts/lib/lib.sh
. "$SCRIPT_DIR/../../../scripts/lib/lib.sh"

say -l spotlight "disabling..."

if _nucleus_resolve_console_user; then
  for hotkey in 64 65; do
    if ! /bin/launchctl asuser "$_nucleus_console_uid" /usr/bin/sudo -H -u "$_nucleus_console_user" \
      /usr/bin/defaults write com.apple.symbolichotkeys AppleSymbolicHotKeys -dict-add "$hotkey" \
      "<dict><key>enabled</key><false/></dict>"; then
      die -l spotlight "failed to disable hotkey $hotkey."
    fi
  done

  if ! /bin/launchctl asuser "$_nucleus_console_uid" /usr/bin/sudo -H -u "$_nucleus_console_user" \
    /System/Library/PrivateFrameworks/SystemAdministration.framework/Resources/activateSettings -u; then
    die -l spotlight "hotkey changes applied; log out/in once to fully activate."
  fi
else
  say -l spotlight "skipped hotkey disable (no active non-root GUI session)."
fi

if ! /usr/bin/mdutil -i off /; then
  die -l spotlight "failed to disable indexing."
fi

if [ -d "/.Spotlight-V100" ]; then
  if ! /bin/rm -rf "/.Spotlight-V100"; then
    # check-suppress:suppression_doc: cache dir may not exist; removal is best-effort cleanup, not a config write
    warn -l spotlight "failed to remove /.Spotlight-V100 cache directory."
  fi
fi

nuc_done -l spotlight
