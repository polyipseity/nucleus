#!/usr/bin/env bash
# Tests: test-lib's nix wrapper routes through `nucleus utils shell run-nix`, the
# one eval-cache repair the scripts and `nucleus apply` share. The ordering itself
# is tests/nucleus/core/test_nix.py; this suite proves the wrapper a suite calls
# reaches it with the caller's own NIX_CONFIG.
set -uo pipefail

SCRIPT_DIR="$(CDPATH='' cd -- "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
REPO_ROOT="$(CDPATH='' cd -- "$SCRIPT_DIR/../.." && pwd -P)"

# shellcheck source=./test-lib.sh
. "$SCRIPT_DIR/test-lib.sh"
init_test_state
# The helper under test deletes its scratch files via the managed safe-delete
# path; point that path at scratch state before any wrapper runs.
ensure_safe_rm_env

# Every attempt's config and stdout/stderr go under the suite's temp HOME, so
# no deletion is needed after the tally and no real nix or sudo is invoked.
_WIRING_BIN="$HOME/wiring-bin"
mkdir -p "$_WIRING_BIN"
export PATH="$_WIRING_BIN:$PATH"
export NIX_CONFIG="max-jobs = 4"
export NUCLEUS_REPO_ROOT="$REPO_ROOT"

cat >"$_WIRING_BIN/nix" <<'SHIM'
#!/usr/bin/env bash
_n="$(wc -l <"$WIRING_CALL_LOG")"
printf '%s\n' "$*" >>"$WIRING_CALL_LOG"
printf '%s\n' "${NIX_CONFIG-<unset>}" >"$WIRING_CONFIG_DIR/attempt-$((_n + 1))"
if [ "$_n" -eq 0 ]; then
  printf '%s\n' "error: don't know how to recreate store derivation '/nix/store/aaa.drv'" >&2
  exit 42
fi
printf '%s\n' 'repair-ok'
SHIM
chmod +x "$_WIRING_BIN/nix"

# Stub only the escalation: -H env is preserved and the KEY=VALUE pair carries
# NIX_CONFIG through sudo, so a retry that fails to forward it is detectable.
cat >"$_WIRING_BIN/sudo" <<'SHIM'
#!/usr/bin/env bash
printf 'sudo:%s:%s\n' "${1-}" "${2-}" >>"$WIRING_SUDO_LOG"
[ "${1-}" = "-H" ] && shift
[ "${1-}" = "env" ] && shift
_assigns=()
while [ "$#" -gt 0 ] && [[ "$1" == *=* ]]; do
  _assigns+=("$1")
  shift
done
exec env "${_assigns[@]}" "$@"
SHIM
chmod +x "$_WIRING_BIN/sudo"

_wiring_case_no=0
_wiring_begin_case() { # <tag>
  _wiring_case_no=$((_wiring_case_no + 1))
  WIRING_CALL_LOG="$HOME/wiring-$_wiring_case_no-calls"
  WIRING_CONFIG_DIR="$HOME/wiring-$_wiring_case_no-configs"
  WIRING_SUDO_LOG="$HOME/wiring-$_wiring_case_no-sudo"
  WIRING_OUT="$HOME/wiring-$_wiring_case_no-out"
  WIRING_ERR="$HOME/wiring-$_wiring_case_no-err"
  WIRING_RC="$HOME/wiring-$_wiring_case_no-rc"
  export WIRING_CALL_LOG WIRING_CONFIG_DIR WIRING_SUDO_LOG WIRING_OUT WIRING_ERR WIRING_RC
  : >"$WIRING_CALL_LOG"
  : >"$WIRING_SUDO_LOG"
  mkdir -p "$WIRING_CONFIG_DIR"
}

_wiring_count() { # <label> <expected> <file>
  local _actual
  _actual=$(wc -l <"$3")
  _actual=$((_actual))
  if [ "$_actual" -eq "$2" ]; then
    assert_pass "$1"
  else
    assert_fail "$1" "expected $_actual to be $2"
  fi
}

_wiring_contains() { # <label> <file> <literal>
  if grep -q -F -- "$3" "$2"; then
    assert_pass "$1"
  else
    assert_fail "$1" "not found in $2: $3"
  fi
}

_wiring_not_contains() { # <label> <file> <literal>
  if grep -q -F -- "$3" "$2"; then
    assert_fail "$1" "unexpectedly found in $2: $3"
  else
    assert_pass "$1"
  fi
}

_wiring_assert_repair() { # <label> <first-attempt-config-literal> <forbidden-on-first>
  local _label="$1" _rc
  _rc=$(cat "$WIRING_RC")
  if [ "$_rc" -eq 0 ]; then
    assert_pass "$_label: named defect is repaired"
  else
    assert_fail "$_label: named defect is repaired" "rc=$_rc stderr=$(cat "$WIRING_ERR")"
  fi
  _wiring_count "$_label: exactly one retry" 2 "$WIRING_CALL_LOG"
  _wiring_contains "$_label: retry disables eval cache" \
    "$WIRING_CONFIG_DIR/attempt-2" "eval-cache = false"
  _wiring_contains "$_label: first attempt keeps caller config" \
    "$WIRING_CONFIG_DIR/attempt-1" "$2"
  _wiring_not_contains "$_label: first attempt is untouched by the repair" \
    "$WIRING_CONFIG_DIR/attempt-1" "$3"
  _wiring_contains "$_label: retry stdout reaches the caller" "$WIRING_OUT" "repair-ok"
  local _warns
  _warns=$(grep -c 'warning:' "$WIRING_ERR")
  _warns=$((_warns))
  if [ "$_warns" -eq 1 ]; then
    assert_pass "$_label: exactly one warning"
  else
    assert_fail "$_label: exactly one warning" "found $_warns in $(cat "$WIRING_ERR")"
  fi
}

# Case 4: test-lib's wrapper retries and keeps the NIX_CONFIG test.sh exported.
_wiring_begin_case test-lib
bash -c '
  set -uo pipefail
  . "$1/src/scripts/tests/test-lib.sh"
  run_nix nix build ./src#probe >"$WIRING_OUT" 2>"$WIRING_ERR"
  printf "%s\n" "$?" >"$WIRING_RC"
' _ "$REPO_ROOT"
_wiring_assert_repair "test-lib run_nix" "max-jobs = 4" "min-free = 0"

finish_tests
