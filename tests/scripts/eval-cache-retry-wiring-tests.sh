#!/usr/bin/env bash
# Tests: apply/check/test nix wrappers route through run_nix_with_eval_cache_repair
# and no build-like nix invocation in the three step files bypasses run_nix.
set -uo pipefail

SCRIPT_DIR="$(CDPATH='' cd -- "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
REPO_ROOT="$(CDPATH='' cd -- "$SCRIPT_DIR/../.." && pwd -P)"

# shellcheck source=./test-lib.sh
. "$SCRIPT_DIR/test-lib.sh"
init_test_state
# The helper under test deletes its scratch files via the managed safe-delete
# path; point that path at scratch state before any wrapper runs.
ensure_safe_rm_env
# shellcheck source=../../src/scripts/lib/lib.sh
. "$REPO_ROOT/src/scripts/lib/lib.sh"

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

_WIRING_SCAN_PY="$HOME/wiring-nix-call-scan.py"
cat >"$_WIRING_SCAN_PY" <<'PY'
import re
import sys

path = sys.argv[1]
subcommand = re.compile(
    r"(?<![\w-])nix\s+(build|eval|config|run|instantiate|flake|develop|shell|"
    r"copy|show|path-info|metadata|hash|describe|log|store|gc|rebuild|print-env)\b"
)
noncalls = {"say", "error", "warn", "notice", "printf", "echo", "section", "nuc_done", "dry_run"}

logical = []
carry = ""
for raw in open(path, encoding="utf-8").read().splitlines():
    text = raw.rstrip()
    if carry:
        carry += " " + text.lstrip()
        if text.endswith("\\"):
            carry = carry[:-1].rstrip()
            continue
        logical.append(carry)
        carry = ""
        continue
    stripped = text.lstrip()
    if not stripped or stripped.startswith("#"):
        continue
    if text.endswith("\\"):
        carry = text[:-1].rstrip()
        continue
    logical.append(stripped)
if carry:
    logical.append(carry)

total = 0
bare = []
for line in logical:
    parts = line.split(None, 1)
    if parts and parts[0] in noncalls:
        continue
    for match in subcommand.finditer(line):
        total += 1
        if "run_nix" not in line[:match.start()]:
            bare.append(line.strip())
            break

print(f"{path}: {total} nix subcommand calls, {len(bare)} bare")
for line in bare:
    print("  BARE: " + line)
# total < 2 guards the scan against passing by matching nothing.
if total < 2 or bare:
    sys.exit(1)
PY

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

_apply_block="$(awk '/^run_nix\(\) \{/ { p = 1 } /^start_sudo_keepalive\(\) \{/ { p = 0 } p { print }' "$REPO_ROOT/src/scripts/apply.sh")"

# Case 1: apply's user-level wrapper fails over to the helper.
_wiring_begin_case apply-user
bash -c '
  set -uo pipefail
  . "$2/src/scripts/lib/lib.sh"
  eval "$1"
  run_nix build ./src#probe >"$WIRING_OUT" 2>"$WIRING_ERR"
  printf "%s\n" "$?" >"$WIRING_RC"
' _ "$_apply_block" "$REPO_ROOT"
_wiring_assert_repair "apply run_nix" "max-jobs = 4" "eval-cache = false"

# Case 2: apply's escalated wrapper retries too, without losing sudo -H env.
_wiring_begin_case apply-root
bash -c '
  set -uo pipefail
  . "$2/src/scripts/lib/lib.sh"
  eval "$1"
  run_nix_as_root build ./src#probe >"$WIRING_OUT" 2>"$WIRING_ERR"
  printf "%s\n" "$?" >"$WIRING_RC"
' _ "$_apply_block" "$REPO_ROOT"
_wiring_assert_repair "apply run_nix_as_root" "max-jobs = 4" "eval-cache = false"
_wiring_count "apply run_nix_as_root: escalates on both attempts" 2 "$WIRING_SUDO_LOG"
_sudo_h_env=$(grep -c '^sudo:-H:env$' "$WIRING_SUDO_LOG")
_sudo_h_env=$((_sudo_h_env))
if [ "$_sudo_h_env" -eq 2 ]; then
  assert_pass "apply run_nix_as_root: uses sudo -H env on both attempts"
else
  assert_fail "apply run_nix_as_root: uses sudo -H env on both attempts" "found $_sudo_h_env of $(cat "$WIRING_SUDO_LOG")"
fi

# Case 3: check-lib's wrapper retries and keeps the NIX_CONFIG check.sh exported.
_wiring_begin_case check-lib
bash -c '
  set -uo pipefail
  . "$1/src/scripts/checks/check-lib.sh"
  run_nix nix build ./src#probe >"$WIRING_OUT" 2>"$WIRING_ERR"
  printf "%s\n" "$?" >"$WIRING_RC"
' _ "$REPO_ROOT"
_wiring_assert_repair "check-lib run_nix" "max-jobs = 4" "min-free = 0"

# Case 4: test-lib's wrapper retries and keeps the NIX_CONFIG test.sh exported.
_wiring_begin_case test-lib
bash -c '
  set -uo pipefail
  . "$1/src/scripts/tests/test-lib.sh"
  run_nix nix build ./src#probe >"$WIRING_OUT" 2>"$WIRING_ERR"
  printf "%s\n" "$?" >"$WIRING_RC"
' _ "$REPO_ROOT"
_wiring_assert_repair "test-lib run_nix" "max-jobs = 4" "min-free = 0"

# Case 5: every build-like nix call in the three step files is wrapped.
_wiring_begin_case step-files
for _rel in \
  src/scripts/checks/check-steps/03-nix-flake-eval.sh \
  src/scripts/checks/check-steps/10-completions-fresh.sh \
  src/scripts/tests/test-steps/04-system-config-build.sh; do
  _scan_out="$HOME/wiring-scan-$_wiring_case_no-$(basename "$_rel")"
  if python3 "$_WIRING_SCAN_PY" "$REPO_ROOT/$_rel" >"$_scan_out"; then
    assert_pass "no bare nix call in $_rel"
  else
    assert_fail "no bare nix call in $_rel" "$(cat "$_scan_out")"
  fi
done

finish_tests
