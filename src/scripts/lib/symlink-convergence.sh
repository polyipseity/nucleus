# shellcheck shell=sh
# Shared symlink convergence for directory-based collections. Every function takes
# the nucleus-utils binary as its first argument, because the flag verbs it runs
# (`symlinks protect` and `symlinks unprotect`) live in `nucleus_utils/symlinks.py`.

# _nucleus_remove_stale_symlinks NUCLEUS_UTILS TARGET_DIR SOURCE_PREFIX LABEL [SKIP_NAMES]
#
# Removes symlinks from TARGET_DIR whose targets start with SOURCE_PREFIX but no longer
# resolve. Broken symlinks stay: the link may still be intentional. SKIP_NAMES is a
# space-separated list of basenames to leave untouched.
_nucleus_remove_stale_symlinks() {
  _nrs_nucleus_utils="$1"
  _nrs_target="$2"
  _nrs_source="$3"
  _nrs_label="$4"
  _nrs_skips="${5:-}"
  find "$_nrs_target" -mindepth 1 -maxdepth 1 -type l | while IFS= read -r _nrs_candidate; do
    _nrs_cname="$(basename "$_nrs_candidate")"
    for _nrs_skip in $_nrs_skips; do
      [ "$_nrs_cname" = "$_nrs_skip" ] && continue 2
    done
    _nrs_ctarget="$(readlink "$_nrs_candidate")"
    case "$_nrs_ctarget" in
    "$_nrs_source"/*)
      if [ ! -e "$_nrs_ctarget" ] && [ ! -L "$_nrs_ctarget" ]; then
        "$_nrs_nucleus_utils" symlinks unprotect "$_nrs_label" "$_nrs_candidate"
        rm "$_nrs_candidate"
        echo "$_nrs_label: removed stale symlink for $_nrs_cname (source removed)"
      fi
      ;;
    esac
  done
}

# _nucleus_converge_symlinks NUCLEUS_UTILS SOURCE_DIR TARGET_DIR LABEL FIND_TYPE \
#   CONFLICT_TEST CONFLICT_MSG_SUFFIX [SKIP_NAMES]
#
# Creates or updates symlinks in TARGET_DIR for each entry in SOURCE_DIR. FIND_TYPE is a
# find(1) type qualifier such as "-type d", or "" for all entry types. CONFLICT_TEST is a
# test(1) operator such as "-d" applied to the target when it exists as a non-symlink; a
# conflict prints "LABEL: LINK_PATH CONFLICT_MSG_SUFFIX" and exits 1.
_nucleus_converge_symlinks() {
  _ncs_nucleus_utils="$1"
  _ncs_source="$2"
  _ncs_target="$3"
  _ncs_label="$4"
  _ncs_find_type="$5"
  _ncs_conflict_test="$6"
  _ncs_conflict_msg_suffix="$7"
  _ncs_skips="${8:-}"
  # shellcheck disable=SC2086 # reason: $_ncs_find_type is a space-separated find type flag list, word splitting intentional
  find "$_ncs_source" -mindepth 1 -maxdepth 1 $_ncs_find_type | while IFS= read -r _ncs_entry; do
    _ncs_name="$(basename "$_ncs_entry")"
    for _ncs_skip in $_ncs_skips; do
      [ "$_ncs_name" = "$_ncs_skip" ] && continue 2
    done
    _ncs_link="$_ncs_target/$_ncs_name"
    if [ -L "$_ncs_link" ]; then
      if [ "$(readlink "$_ncs_link")" = "$_ncs_entry" ]; then
        continue
      fi
      "$_ncs_nucleus_utils" symlinks unprotect "$_ncs_label" "$_ncs_link"
      rm "$_ncs_link"
      ln -s "$_ncs_entry" "$_ncs_link"
      "$_ncs_nucleus_utils" symlinks protect "$_ncs_label" "$_ncs_link"
      echo "$_ncs_label: updated $_ncs_target/$_ncs_name -> $_ncs_entry"
    elif test "$_ncs_conflict_test" "$_ncs_link"; then
      echo "$_ncs_label: error: $_ncs_link $_ncs_conflict_msg_suffix" >&2
      exit 1
    else
      ln -s "$_ncs_entry" "$_ncs_link"
      "$_ncs_nucleus_utils" symlinks protect "$_ncs_label" "$_ncs_link"
      echo "$_ncs_label: linked $_ncs_target/$_ncs_name -> $_ncs_entry"
    fi
  done
}

# _nucleus_converge_overlay_entry NUCLEUS_UTILS SOURCE_PATH TARGET_LINK LABEL \
#   CONFLICT_TEST CONFLICT_MSG_SUFFIX
#
# Symlinks one overlay-resolved first-level config entry into TARGET_LINK. The
# merged helpers below resolve the entry through nucleus-utils.
_nucleus_converge_overlay_entry() {
  _coe_nucleus_utils="$1"
  _coe_source="$2"
  _coe_link="$3"
  _coe_label="$4"
  _coe_conflict_test="$5"
  _coe_conflict_msg_suffix="$6"
  if [ -L "$_coe_link" ]; then
    if [ "$(readlink "$_coe_link")" = "$_coe_source" ]; then
      return 0
    fi
    "$_coe_nucleus_utils" symlinks unprotect "$_coe_label" "$_coe_link"
    rm "$_coe_link"
    ln -s "$_coe_source" "$_coe_link"
    "$_coe_nucleus_utils" symlinks protect "$_coe_label" "$_coe_link"
    echo "$_coe_label: updated $_coe_link -> $_coe_source"
  elif test "$_coe_conflict_test" "$_coe_link"; then
    echo "$_coe_label: error: $_coe_link $_coe_conflict_msg_suffix" >&2
    exit 1
  else
    ln -s "$_coe_source" "$_coe_link"
    "$_coe_nucleus_utils" symlinks protect "$_coe_label" "$_coe_link"
    echo "$_coe_label: linked $_coe_link -> $_coe_source"
  fi
}

# _nucleus_converge_merged_config_symlinks NUCLEUS_UTILS REPO_ROOT USERNAME CONFIG_NAME \
#   TARGET_DIR LABEL FIND_TYPE CONFLICT_TEST CONFLICT_MSG_SUFFIX [SKIP_NAMES]
#
# Converges first-level merged overlay entries into TARGET_DIR, skipping SKIP_NAMES.
# REPO_ROOT is the live checkout the caller resolved with derive_repo_root.
_nucleus_converge_merged_config_symlinks() {
  _cmc_nucleus_utils="$1"
  _cmc_repo_root="$2"
  _cmc_username="$3"
  _cmc_config_name="$4"
  _cmc_target="$5"
  _cmc_label="$6"
  _cmc_find_type="$7"
  _cmc_conflict_test="$8"
  _cmc_conflict_msg_suffix="$9"
  _cmc_skips="${10:-}"
  while IFS= read -r _cmc_entry_name; do
    [ -n "$_cmc_entry_name" ] || continue
    for _cmc_skip in $_cmc_skips; do
      [ "$_cmc_entry_name" = "$_cmc_skip" ] && continue 2
    done
    _cmc_source="$("$_cmc_nucleus_utils" user-config entry "$_cmc_repo_root" "$_cmc_username" "$_cmc_config_name" "$_cmc_entry_name")"
    if [ -n "$_cmc_find_type" ] && [ ! -d "$_cmc_source" ]; then
      continue
    fi
    if [ -z "$_cmc_find_type" ] || [ -d "$_cmc_source" ]; then
      _nucleus_converge_overlay_entry \
        "$_cmc_nucleus_utils" \
        "$_cmc_source" "$_cmc_target/$_cmc_entry_name" "$_cmc_label" \
        "$_cmc_conflict_test" "$_cmc_conflict_msg_suffix"
    fi
  done <<EOF
$("$_cmc_nucleus_utils" user-config list "$_cmc_repo_root" "$_cmc_username" "$_cmc_config_name")
EOF
}

# _nucleus_remove_stale_merged_symlinks NUCLEUS_UTILS REPO_ROOT TARGET_DIR USERNAME \
#   CONFIG_NAME LABEL [SKIP_NAMES]
_nucleus_remove_stale_merged_symlinks() {
  _rsm_nucleus_utils="$1"
  _rsm_repo_root="$2"
  _rsm_target="$3"
  _rsm_username="$4"
  _rsm_config_name="$5"
  _rsm_label="$6"
  _rsm_skips="${7:-}"
  find "$_rsm_target" -mindepth 1 -maxdepth 1 -type l | while IFS= read -r _rsm_candidate; do
    _rsm_cname="$(basename "$_rsm_candidate")"
    for _rsm_skip in $_rsm_skips; do
      [ "$_rsm_cname" = "$_rsm_skip" ] && continue 2
    done
    _rsm_ctarget="$(readlink "$_rsm_candidate")"
    # check-suppress:suppression_doc: registry lookup may fail for unmanaged child names; empty expected skips stale cleanup.
    _rsm_expected="$("$_rsm_nucleus_utils" user-config entry "$_rsm_repo_root" "$_rsm_username" "$_rsm_config_name" "$_rsm_cname" 2>/dev/null || true)"
    if [ -n "$_rsm_expected" ] && [ "$_rsm_ctarget" = "$_rsm_expected" ]; then
      if [ ! -e "$_rsm_ctarget" ] && [ ! -L "$_rsm_ctarget" ]; then
        "$_rsm_nucleus_utils" symlinks unprotect "$_rsm_label" "$_rsm_candidate"
        rm "$_rsm_candidate"
        echo "$_rsm_label: removed stale symlink for $_rsm_cname (source removed)"
      fi
    fi
  done
}
