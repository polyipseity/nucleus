#!/usr/bin/env bash
# Tests for the shell pieces nucleus-gc still depends on: profile expiry through
# lib.sh, how log-gc.sh resolves the nucleus-logs entry point, and the store-lock
# wait helper in gc-nix.sh. Log rotation, expiry, and the SYSTEM-log escalation
# moved to python with the command; tests/nucleus_gc/test_logs.py covers them.

set -euo pipefail

SCRIPT_DIR="$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd -P)"
# shellcheck source=./test-lib.sh
. "$SCRIPT_DIR/test-lib.sh"

LIB_SH="$SCRIPT_DIR/../../src/scripts/lib/lib.sh"
EXPIRE_SH="$SCRIPT_DIR/../../src/scripts/lib/expire-profile-generations.sh"
GC_NIX_SH="$SCRIPT_DIR/../../src/scripts/lib/gc-nix.sh"
LOG_GC_SH="$SCRIPT_DIR/../../src/scripts/services/log-gc.sh"

ensure_safe_rm_env
init_test_state

# ---- Test A: sudo -H is passed for profile expiry ----

test_sudo_h_passed_when_sudo_true() {
  local mock_dir work
  mock_dir="$(mktemp -d)"
  work="$(mktemp -d)"
  cat >"$mock_dir/sudo" <<'EOF'
#!/usr/bin/env bash
echo "SUDO_CALLED" >> "$MOCK_RECORD"
printf '%s\n' "$@" >> "$MOCK_RECORD"
EOF
  cat >"$mock_dir/nix-env" <<'EOF'
#!/usr/bin/env bash
echo "NIXENV_CALLED" >> "$MOCK_RECORD"
printf '%s\n' "$@" >> "$MOCK_RECORD"
EOF
  chmod +x "$mock_dir/sudo" "$mock_dir/nix-env"
  export MOCK_RECORD="$work/record.txt"
  : >"$MOCK_RECORD"

  PATH="$mock_dir:$PATH" NUCLEUS_GC_PROFILE_SUDO=true bash -c '
    . "$1"; . "$2"
    _expire_profile_generations_run_nix_env /nix/var/nix/profiles/system --delete-generations 9999d
  ' nucleus-gc-test "$LIB_SH" "$EXPIRE_SH" >/dev/null 2>&1

  if grep -q 'SUDO_CALLED' "$MOCK_RECORD" && grep -q '\-H' "$MOCK_RECORD" && grep -q 'nix-env' "$MOCK_RECORD"; then
    assert_pass "sudo -H passed to nix-env when NUCLEUS_GC_PROFILE_SUDO=true"
  else
    assert_fail "sudo-h-present" "sudo -H not recorded: $(cat "$MOCK_RECORD")"
  fi
  rm -rf "$mock_dir" "$work"
}

test_nix_env_direct_when_sudo_false() {
  local mock_dir work
  mock_dir="$(mktemp -d)"
  work="$(mktemp -d)"
  cat >"$mock_dir/sudo" <<'EOF'
#!/usr/bin/env bash
echo "SUDO_CALLED" >> "$MOCK_RECORD"
EOF
  cat >"$mock_dir/nix-env" <<'EOF'
#!/usr/bin/env bash
echo "NIXENV_CALLED" >> "$MOCK_RECORD"
printf '%s\n' "$@" >> "$MOCK_RECORD"
EOF
  chmod +x "$mock_dir/sudo" "$mock_dir/nix-env"
  export MOCK_RECORD="$work/record.txt"
  : >"$MOCK_RECORD"

  PATH="$mock_dir:$PATH" NUCLEUS_GC_PROFILE_SUDO=false bash -c '
    . "$1"; . "$2"
    _expire_profile_generations_run_nix_env /nix/var/nix/profiles/system --delete-generations 9999d
  ' nucleus-gc-test "$LIB_SH" "$EXPIRE_SH" >/dev/null 2>&1

  if grep -q 'NIXENV_CALLED' "$MOCK_RECORD" && ! grep -q 'SUDO_CALLED' "$MOCK_RECORD"; then
    assert_pass "nix-env invoked directly (no sudo) when NUCLEUS_GC_PROFILE_SUDO=false"
  else
    assert_fail "nixenv-direct" "unexpected record: $(cat "$MOCK_RECORD")"
  fi
  rm -rf "$mock_dir" "$work"
}

# ---- Test D: log-gc.sh resolves the log app when the seam is unset ----

test_log_gc_uses_root_scripts_when_bin_unset() {
  local work fixture rc record
  work="$(mktemp -d)"
  fixture="$work/repo"
  mkdir -p "$fixture/scripts"
  cat >"$fixture/scripts/logs.sh" <<'EOF'
#!/usr/bin/env bash
printf '%s\n' "$*" >>"$LOG_GC_RECORD"
EOF
  chmod +x "$fixture/scripts/logs.sh"
  export LOG_GC_RECORD="$work/record.txt"
  : >"$LOG_GC_RECORD"

  rc=0
  (unset NUCLEUS_LOGS_BIN && NUCLEUS_REPO_ROOT="$fixture" bash "$LOG_GC_SH" user) || rc=$?
  record="$(cat "$LOG_GC_RECORD")"

  if [ "$rc" -eq 0 ] && [ "$record" = "gc --scope user" ]; then
    assert_pass "log-gc.sh runs the checkout's logs app when NUCLEUS_LOGS_BIN is unset"
  else
    assert_fail "log-gc-root" "rc=$rc record: $record"
  fi
  unset LOG_GC_RECORD
  rm -rf "$work"
}

# ---- Test E: log-gc.sh refuses to guess the log app ----

test_log_gc_dies_without_root() {
  local work tree err rc
  work="$(mktemp -d)"
  tree="$work/tree/src/scripts"
  mkdir -p "$tree/services" "$tree/lib"
  cp "$LOG_GC_SH" "$tree/services/log-gc.sh"
  cp "$LIB_SH" "$tree/lib/lib.sh"
  cp "$SCRIPT_DIR/../../src/scripts/lib/bash-guard.sh" "$tree/lib/bash-guard.sh"
  cp "$SCRIPT_DIR/../../src/scripts/lib/apply-history.sh" "$tree/lib/apply-history.sh"
  cp "$SCRIPT_DIR/../../src/scripts/lib/bundle-freshness.sh" "$tree/lib/bundle-freshness.sh"

  # The copy sits outside the checkout and git is kept below it, so every source
  # derive_repo_root consults is absent or rejected.
  rc=0
  err="$(cd "$work" && unset NUCLEUS_REPO_ROOT && GIT_CEILING_DIRECTORIES="$work" \
    NUCLEUS_REPO_ROOT_SYSTEM_FILE="$work/absent-repo-root" \
    bash "$tree/services/log-gc.sh" user 2>&1 >/dev/null)" || rc=$?

  if [ "$rc" -ne 0 ] && grep -q 'NUCLEUS_LOGS_BIN' <<<"$err" && grep -q 'repo-root' <<<"$err"; then
    assert_pass "log-gc.sh fails and names NUCLEUS_LOGS_BIN when the root is unresolvable"
  else
    assert_fail "log-gc-unresolvable" "rc=$rc stderr: $err"
  fi
  rm -rf "$work"
}

# ---- Test G: nix GC wait reports progress while lock wait is observed ----

test_nix_gc_wait_reports_progress() {
  local work fake_gc gc_func out rc
  work="$(mktemp -d)"
  fake_gc="$work/fake-nix-collect-garbage.sh"
  cat >"$fake_gc" <<'EOF'
#!/usr/bin/env bash
printf '%s\n' 'waiting for the big garbage collector lock...'
sleep 3
EOF
  chmod +x "$fake_gc"

  gc_func="$(extract_func run_nix_gc_with_wait_progress "$GC_NIX_SH")"

  rc=0
  out="$(
    NUCLEUS_NIX_COLLECT_GARBAGE_BIN="$fake_gc" \
      NUCLEUS_GC_LOCK_WAIT_DEADLINE=10 \
      NUCLEUS_GC_LOCK_WAIT_PROGRESS_INTERVAL=1 \
      bash -c '
      . "$1"
      '"$gc_func"'
      run_nix_gc_with_wait_progress 7d
    ' nucleus-gc-test "$LIB_SH" 2>&1
  )" || rc=$?

  if [ "$rc" -eq 0 ] &&
    grep -q 'waiting for the big garbage collector lock...' <<<"$out" &&
    grep -q 'waiting for the Nix garbage collector lock (elapsed ' <<<"$out"; then
    assert_pass "nix GC lock wait emits bounded progress while waiting"
  else
    assert_fail "nix-gc-wait-progress" "rc=$rc output: $out"
  fi
  rm -rf "$work"
}

# ---- Test H: nix GC wait deadline exits non-zero with elapsed context ----

test_nix_gc_wait_deadline_fails() {
  local work fake_gc gc_func out rc
  work="$(mktemp -d)"
  fake_gc="$work/fake-nix-collect-garbage.sh"
  cat >"$fake_gc" <<'EOF'
#!/usr/bin/env bash
printf '%s\n' 'waiting for the big garbage collector lock...'
sleep 10
EOF
  chmod +x "$fake_gc"

  gc_func="$(extract_func run_nix_gc_with_wait_progress "$GC_NIX_SH")"

  rc=0
  out="$(
    NUCLEUS_NIX_COLLECT_GARBAGE_BIN="$fake_gc" \
      NUCLEUS_GC_LOCK_WAIT_DEADLINE=2 \
      NUCLEUS_GC_LOCK_WAIT_PROGRESS_INTERVAL=1 \
      bash -c '
      . "$1"
      '"$gc_func"'
      run_nix_gc_with_wait_progress 7d
    ' nucleus-gc-test "$LIB_SH" 2>&1
  )" || rc=$?

  if [ "$rc" -ne 0 ] &&
    grep -q 'timed out waiting for nix-collect-garbage after' <<<"$out" &&
    grep -q 'Nix garbage collector lock' <<<"$out"; then
    assert_pass "nix GC lock wait deadline exits non-zero with elapsed time and waited-on lock"
  else
    assert_fail "nix-gc-wait-deadline" "rc=$rc output: $out"
  fi
  rm -rf "$work"
}

# ---- Run tests ----

section 1 "gc log tests"
echo ""

test_sudo_h_passed_when_sudo_true
test_nix_env_direct_when_sudo_false
test_log_gc_uses_root_scripts_when_bin_unset
test_log_gc_dies_without_root
test_nix_gc_wait_reports_progress
test_nix_gc_wait_deadline_fails

finish_tests
