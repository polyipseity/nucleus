#!/usr/bin/env bash
# shellcheck source=./test-lib.sh
# Tests for src/scripts/configs/merge-libreoffice-xcu.py
#
# Verifies the Python merge script correctly:
#   • Creates a new XCU file from scratch
#   • Updates existing values
#   • Inserts new props into existing items
#   • Creates new items
#
# Run with: bash tests/scripts/merge-libreoffice-xcu-tests.sh

. "$(CDPATH='' cd -- "$(dirname "${BASH_SOURCE[0]}")" && pwd)/test-lib.sh"

REPO_ROOT="$(CDPATH='' cd -- "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
MERGE_SCRIPT="$REPO_ROOT/src/scripts/configs/merge-libreoffice-xcu.py"

PYTHON3=python3
require_command python3 "python3 is required to exercise the merge script"

TMPDIR_TEST="$(mktemp -d)"
trap 'rm -rf "$TMPDIR_TEST"' EXIT

# ── Test: create new file ────────────────────────────────────────────
test_create_new_file() {
  local xcu="$TMPDIR_TEST/create.xcu"
  "$PYTHON3" "$MERGE_SCRIPT" "$xcu" \
    "/org.openoffice.UserProfile/Data|givenname|Alice" \
    "/org.openoffice.UserProfile/Data|sn|Smith" 2>&1

  if [ ! -f "$xcu" ]; then
    assert_fail "create_new_file: XCU file created" "file missing"
    return
  fi

  if grep -q 'givenname' "$xcu" && grep -q 'Alice' "$xcu"; then
    assert_pass "create_new_file: givenname entry present"
  else
    assert_fail "create_new_file: givenname entry present" "entry not found in XCU"
  fi

  if grep -q 'sn' "$xcu" && grep -q 'Smith' "$xcu"; then
    assert_pass "create_new_file: sn entry present"
  else
    assert_fail "create_new_file: sn entry present" "entry not found in XCU"
  fi
}

# ── Test: update existing value ──────────────────────────────────────
test_update_existing_value() {
  local xcu="$TMPDIR_TEST/update.xcu"
  # Create initial file.
  "$PYTHON3" "$MERGE_SCRIPT" "$xcu" \
    "/org.openoffice.Office.Common/Security/Scripting|RemovePersonalInfoOnSaving|false" 2>&1
  # Update the value.
  "$PYTHON3" "$MERGE_SCRIPT" "$xcu" \
    "/org.openoffice.Office.Common/Security/Scripting|RemovePersonalInfoOnSaving|true" 2>&1

  local count
  count=$(grep -c 'RemovePersonalInfoOnSaving' "$xcu" 2>/dev/null || echo 0)
  if [ "$count" -eq 1 ]; then
    assert_pass "update_existing_value: no duplicate entry"
  else
    assert_fail "update_existing_value: no duplicate entry" "found $count occurrences"
  fi

  if grep -q 'true' "$xcu"; then
    assert_pass "update_existing_value: value updated to true"
  else
    assert_fail "update_existing_value: value updated to true" "value not found"
  fi
}

# ── Test: insert prop into existing item ──────────────────────────────
test_insert_prop_into_existing_item() {
  local xcu="$TMPDIR_TEST/insert-prop.xcu"
  # Create initial file with one prop under an item.
  "$PYTHON3" "$MERGE_SCRIPT" "$xcu" \
    "/org.openoffice.UserProfile/Data|givenname|Alice" 2>&1
  # Insert a second prop into the same item.
  "$PYTHON3" "$MERGE_SCRIPT" "$xcu" \
    "/org.openoffice.UserProfile/Data|sn|Smith" 2>&1

  if grep -q 'givenname' "$xcu" && grep -q 'sn' "$xcu"; then
    assert_pass "insert_prop_into_existing_item: both props present"
  else
    assert_fail "insert_prop_into_existing_item: both props present" "missing prop"
  fi
}

# ── Test: create new item ────────────────────────────────────────────
test_create_new_item() {
  local xcu="$TMPDIR_TEST/new-item.xcu"
  # Create initial file with one item.
  "$PYTHON3" "$MERGE_SCRIPT" "$xcu" \
    "/org.openoffice.UserProfile/Data|givenname|Alice" 2>&1
  # Add a different item.
  "$PYTHON3" "$MERGE_SCRIPT" "$xcu" \
    "/org.openoffice.Office.Common/Security/Scripting|RemovePersonalInfoOnSaving|true" 2>&1

  local item_count
  item_count=$(grep -o 'oor:path=' "$xcu" | wc -l)
  if [ "$item_count" -eq 2 ]; then
    assert_pass "create_new_item: two distinct items present"
  else
    assert_fail "create_new_item: two distinct items present" "found $item_count items"
  fi
}

# ── Test: empty string value ─────────────────────────────────────────
test_empty_string_value() {
  local xcu="$TMPDIR_TEST/empty-value.xcu"
  "$PYTHON3" "$MERGE_SCRIPT" "$xcu" \
    "/org.openoffice.UserProfile/Data|mail|" 2>&1

  if grep -q 'mail' "$xcu" && grep -qE '<value\s*/>' "$xcu"; then
    assert_pass "empty_string_value: empty value element created"
  else
    assert_fail "empty_string_value: empty value element created" "empty value not found"
  fi
}

mtime_of() {
  local _mtime
  # GNU `stat -f` means --file-system and exits 0, so never branch on exit
  # status alone. Validate both candidates as bare integers.
  for _mtime in "$(stat -c %Y "$1" 2>/dev/null)" "$(stat -f %m "$1" 2>/dev/null)"; do
    case "$_mtime" in
    '' | *[!0-9]*) continue ;;
    esac
    printf '%s' "$_mtime"
    return 0
  done
  return 1
}

# ── Test: idempotent no-op when values already hold ──────────────────
test_idempotent_noop() {
  local xcu="$TMPDIR_TEST/idempotent.xcu"
  "$PYTHON3" "$MERGE_SCRIPT" "$xcu" \
    "/org.openoffice.Office.Common/Misc|FirstRun|false" \
    "/org.openoffice.Setup/Product|WhatsNewDialog|false" 2>&1

  local before_hash after_hash before_mtime after_mtime
  before_hash="$(shasum "$xcu" | awk '{print $1}')"
  before_mtime="$(mtime_of "$xcu")"

  sleep 1
  "$PYTHON3" "$MERGE_SCRIPT" "$xcu" \
    "/org.openoffice.Office.Common/Misc|FirstRun|false" \
    "/org.openoffice.Setup/Product|WhatsNewDialog|false" 2>&1

  after_hash="$(shasum "$xcu" | awk '{print $1}')"
  after_mtime="$(mtime_of "$xcu")"

  if [ "$before_hash" = "$after_hash" ]; then
    assert_pass "idempotent_noop: second run leaves file byte-identical"
  else
    assert_fail "idempotent_noop: second run leaves file byte-identical" "hash changed"
  fi

  # Mtime is only a stable signal when the content is unchanged; a rewrite can
  # land in the same second on second-resolution filesystems.
  if [ "$before_hash" = "$after_hash" ]; then
    if [ "$before_mtime" = "$after_mtime" ]; then
      assert_pass "idempotent_noop: second run leaves mtime unchanged"
    else
      assert_fail "idempotent_noop: second run leaves mtime unchanged" "mtime $before_mtime -> $after_mtime"
    fi
  fi
}

# ── Test: welcome suppression entries land, everything else untouched ──
test_welcome_suppression_entries() {
  local xcu="$TMPDIR_TEST/welcome.xcu"
  # Seed with FirstRun=true (simulates live state) and unrelated entries.
  "$PYTHON3" "$MERGE_SCRIPT" "$xcu" \
    "/org.openoffice.Office.Common/Misc|FirstRun|true" \
    "/org.openoffice.Office.Common/Misc|ShowTipOfTheDay|true" \
    "/org.openoffice.UserProfile/Data|givenname|Alice" 2>&1
  local before="$TMPDIR_TEST/welcome.before.xcu"
  cp "$xcu" "$before"

  "$PYTHON3" "$MERGE_SCRIPT" "$xcu" \
    "/org.openoffice.Office.Common/Misc|FirstRun|false" \
    "/org.openoffice.Setup/Product|WhatsNewDialog|false" 2>&1

  if grep 'FirstRun' "$xcu" | grep -q '>false<'; then
    assert_pass "welcome_suppression: FirstRun set to false"
  else
    assert_fail "welcome_suppression: FirstRun set to false" "FirstRun not false"
  fi

  if grep -q 'oor:name="WhatsNewDialog"' "$xcu" && grep 'WhatsNewDialog' "$xcu" | grep -q '>false<'; then
    assert_pass "welcome_suppression: WhatsNewDialog=false present"
  else
    assert_fail "welcome_suppression: WhatsNewDialog=false present" "WhatsNewDialog not found"
  fi

  # Everything else untouched: diff should only mention the two managed entries.
  local diff_output unexpected
  diff_output="$(diff -u "$before" "$xcu" | grep '^[+-]' | grep -v '^[+-][+-][+-]' || true)"
  unexpected="$(printf '%s\n' "$diff_output" | grep -v 'FirstRun' | grep -v 'WhatsNewDialog' || true)"
  if [ -z "$unexpected" ]; then
    assert_pass "welcome_suppression: no unrelated changes in diff"
  else
    assert_fail "welcome_suppression: no unrelated changes in diff" "unexpected: $unexpected"
  fi
}

# ── Test: update check suppression entries ───────────────────────────
test_update_check_entries() {
  local xcu="$TMPDIR_TEST/update-check.xcu"
  # Seed with AutoCheckEnabled=true (simulates default) and an unrelated entry.
  "$PYTHON3" "$MERGE_SCRIPT" "$xcu" \
    "/org.openoffice.Office.Jobs/Jobs/UpdateCheck/Arguments|AutoCheckEnabled|true" \
    "/org.openoffice.Office.Common/Misc|ShowTipOfTheDay|true" 2>&1
  local before="$TMPDIR_TEST/update-check.before.xcu"
  cp "$xcu" "$before"

  "$PYTHON3" "$MERGE_SCRIPT" "$xcu" \
    "/org.openoffice.Office.Jobs/Jobs/UpdateCheck/Arguments|AutoCheckEnabled|false" \
    "/org.openoffice.Office.Jobs/Jobs/UpdateCheck/Arguments|AutoDownloadEnabled|false" 2>&1

  if grep 'AutoCheckEnabled' "$xcu" | grep -q '>false<'; then
    assert_pass "update_check: AutoCheckEnabled set to false"
  else
    assert_fail "update_check: AutoCheckEnabled set to false" "AutoCheckEnabled not false"
  fi

  if grep -q 'oor:name="AutoDownloadEnabled"' "$xcu" && grep 'AutoDownloadEnabled' "$xcu" | grep -q '>false<'; then
    assert_pass "update_check: AutoDownloadEnabled=false present"
  else
    assert_fail "update_check: AutoDownloadEnabled=false present" "AutoDownloadEnabled not found"
  fi

  local diff_output unexpected
  diff_output="$(diff -u "$before" "$xcu" | grep '^[+-]' | grep -v '^[+-][+-][+-]' || true)"
  unexpected="$(printf '%s\n' "$diff_output" | grep -v 'AutoCheckEnabled' | grep -v 'AutoDownloadEnabled' || true)"
  if [ -z "$unexpected" ]; then
    assert_pass "update_check: no unrelated changes in diff"
  else
    assert_fail "update_check: no unrelated changes in diff" "unexpected: $unexpected"
  fi
}

# ── Test: live XCU round-trip proof ──────────────────────────────────
test_welcome_suppression_live_xcu() {
  local live_xcu="$HOME/Library/Application Support/LibreOffice/4/user/registrymodifications.xcu"
  if [ ! -f "$live_xcu" ]; then
    assert_pass "welcome_live_xcu: skipped (live XCU not present)"
    return
  fi

  local before="$TMPDIR_TEST/live.before.xcu"
  local after="$TMPDIR_TEST/live.after.xcu"
  cp "$live_xcu" "$before"
  cp "$live_xcu" "$after"

  "$PYTHON3" "$MERGE_SCRIPT" "$after" \
    "/org.openoffice.Office.Common/Misc|FirstRun|false" \
    "/org.openoffice.Setup/Product|WhatsNewDialog|false" 2>&1

  # Canonicalize through the same serializer so the diff reflects content
  # changes, not formatting differences between LibreOffice and ElementTree.
  "$PYTHON3" - "$before" "$after" <<'PY'
import sys, xml.etree.ElementTree as ET
for path in sys.argv[1:]:
    ET.register_namespace('oor', 'http://openoffice.org/2001/registry')
    ET.register_namespace('xlink', 'http://www.w3.org/1999/xlink')
    tree = ET.parse(path)
    tree.write(path, xml_declaration=True, encoding='UTF-8')
PY

  if grep 'FirstRun' "$after" | grep -q '>false<'; then
    assert_pass "welcome_live_xcu: FirstRun set to false"
  else
    assert_fail "welcome_live_xcu: FirstRun set to false" "FirstRun not false"
  fi

  if grep -q 'oor:name="WhatsNewDialog"' "$after" && grep 'WhatsNewDialog' "$after" | grep -q '>false<'; then
    assert_pass "welcome_live_xcu: WhatsNewDialog=false present"
  else
    assert_fail "welcome_live_xcu: WhatsNewDialog=false present" "WhatsNewDialog not found"
  fi

  local hunk_count
  hunk_count="$(diff -u "$before" "$after" | grep -c '^@@' || true)"
  if [ "$hunk_count" -eq 2 ]; then
    assert_pass "welcome_live_xcu: diff shows exactly the two managed entry changes"
  else
    assert_fail "welcome_live_xcu: diff shows exactly the two managed entry changes" "expected 2 hunks, got $hunk_count"
  fi

  # Every changed line belongs to a hunk that touches a managed entry.
  # Per-line filtering is too strict here because LibreOffice can pack multiple
  # props onto one <item> line; adding WhatsNewDialog to a shared Setup/Product
  # line makes the untouched sibling prop appear in the diff.
  local rc=0
  "$PYTHON3" - "$before" "$after" <<'PY'
import difflib, sys
before = open(sys.argv[1], encoding='utf-8').readlines()
after = open(sys.argv[2], encoding='utf-8').readlines()
hunks, current = [], []
for line in difflib.unified_diff(before, after):
    if line.startswith('@@'):
        if current:
            hunks.append(current)
        current = []
    elif line.startswith(('+', '-')) and not line.startswith(('+++', '---')):
        current.append(line)
if current:
    hunks.append(current)
bad = [h for h in hunks if not any('FirstRun' in l or 'WhatsNewDialog' in l for l in h)]
sys.exit(1 if bad else 0)
PY
  rc=$?
  if [ "$rc" -eq 0 ]; then
    assert_pass "welcome_live_xcu: every diff hunk touches a managed entry"
  else
    assert_fail "welcome_live_xcu: every diff hunk touches a managed entry" "found hunk without managed entry"
  fi
}

# ── Run all tests ────────────────────────────────────────────────────
section "merge-libreoffice-xcu" "Python XCU merge script tests"

test_create_new_file
test_update_existing_value
test_insert_prop_into_existing_item
test_create_new_item
test_empty_string_value
test_idempotent_noop
test_welcome_suppression_entries
test_update_check_entries
test_welcome_suppression_live_xcu

# ── Summary ──────────────────────────────────────────────────────────
finish_tests
