#!/usr/bin/env bash
# Set drag-zoom-speed to 25.0 (upstream default 100.0) in the active user
# gimprc.
#
# Why: mouse-wheel zoom on macOS uses native scroll deltas and has no
# equivalent persisted sensitivity token, so this is the closest supported
# persistent control.
#
# WHY: target the major.minor branch of the provisioned GIMP.app instead of a
# hardcoded version list, so upgrades keep working.

SCRIPT_DIR="$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd -P)"
# shellcheck source=../lib/bash-guard.sh
. "$SCRIPT_DIR/../lib/bash-guard.sh"
bash_guard_require 5 1 configure-gimp-scroll-sensitivity
# shellcheck source=../lib/lib.sh
. "$SCRIPT_DIR/../lib/lib.sh"
# shellcheck source=../lib/macos-console-user.sh
. "$SCRIPT_DIR/../lib/macos-console-user.sh"

if _nucleus_resolve_console_user; then
  console_home="$(/usr/bin/dscl . -read "/Users/$_nucleus_console_user" NFSHomeDirectory 2>/dev/null | /usr/bin/awk '{print $2}')"
  if [ -z "$console_home" ]; then
    console_home="/Users/$_nucleus_console_user"
  fi

  # check-suppress:suppression_doc: id -gn may fail if console session ended; empty group is handled by downstream chown guards.
  console_group="$(/usr/bin/id -gn "$_nucleus_console_user" 2>/dev/null || true)"

  gimp_app_info="/Applications/GIMP.app/Contents/Info"
  gimp_version_raw=""
  if [ -d "/Applications/GIMP.app" ]; then
    # check-suppress:suppression_doc: GIMP may not be deployed yet; version probe expected to fail.
    gimp_version_raw="$(/usr/bin/defaults read "$gimp_app_info" CFBundleShortVersionString 2>/dev/null || true)"
  fi

  # 3.2.4 -> 3.2
  gimp_version_branch="$(printf '%s' "$gimp_version_raw" | /usr/bin/awk -F. 'NF >= 2 { print $1 "." $2 }')"
  if [ -z "$gimp_version_branch" ]; then
    nucleus-utils output warn --label gimp "unable to determine installed GIMP major.minor version from /Applications/GIMP.app; skipping sensitivity convergence."
  else
    gimprc_dir="$console_home/Library/Application Support/GIMP/$gimp_version_branch"
    gimprc_file="$gimprc_dir/gimprc"

    if ! /bin/mkdir -p "$gimprc_dir"; then
      nucleus-utils output die --label gimp "failed to create $gimprc_dir." || exit 1
    else
      if [ ! -f "$gimprc_file" ]; then
        if ! /usr/bin/touch "$gimprc_file"; then
          nucleus-utils output die --label gimp "failed to create $gimprc_file." || exit 1
        fi
      fi

      if [ -f "$gimprc_file" ]; then
        # WHY: only the drag-zoom-speed token is touched, so every other user
        # setting survives.
        if /usr/bin/grep -Eq '^\(drag-zoom-speed[[:space:]]+[^)]*\)$' "$gimprc_file"; then
          if ! /usr/bin/sed -E -i.bak 's#^\(drag-zoom-speed[[:space:]]+[^)]*\)$#(drag-zoom-speed 25.0)#' "$gimprc_file"; then
            nucleus-utils output die --label gimp "failed to update drag-zoom-speed in $gimprc_file." || exit 1
          fi
          /bin/rm -f "$gimprc_file.bak"
        else
          if ! printf '\n(drag-zoom-speed 25.0)\n' >>"$gimprc_file"; then
            nucleus-utils output die --label gimp "failed to append drag-zoom-speed to $gimprc_file." || exit 1
          fi
        fi

        if [ -n "$console_group" ]; then
          if ! /usr/sbin/chown "$_nucleus_console_user:$console_group" "$gimprc_file"; then
            nucleus-utils output die --label gimp "failed to set ownership on $gimprc_file." || exit 1
          fi
        else
          if ! /usr/sbin/chown "$_nucleus_console_user" "$gimprc_file"; then
            nucleus-utils output die --label gimp "failed to set ownership on $gimprc_file." || exit 1
          fi
        fi
      fi
    fi
  fi
fi
