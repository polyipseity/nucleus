#!/usr/bin/env bash
# Tests: the apply-failure collector discovers derivations from failure context and writes each evidence section without deleting store state.
set -uo pipefail

SCRIPT_DIR="$(CDPATH='' cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
REPO_ROOT="$(CDPATH='' cd -- "$SCRIPT_DIR/../.." && pwd -P)"

# shellcheck source=test-lib.sh
. "$SCRIPT_DIR/test-lib.sh"
init_test_state
ensure_safe_rm_env

collector="$REPO_ROOT/src/scripts/diagnostics/collect-apply-failure.sh"
report="$HOME/apply-failure-report.txt"
stub_bin="$(mktemp -d)"
fail_bin="$(mktemp -d)"
# WHY: both stub trees are suite-owned temp state; safe-rm routing comes from ensure_safe_rm_env.
trap 'rm -rf "$stub_bin" "$fail_bin"' EXIT
printf '%s\n%s\n' "$stub_bin" "$fail_bin" >"$HOME/stub-dirs"

synthetic_failing_drv='/nix/store/zzzz1111222233334444555566667777-darwin-system-99.01.synthetic.drv'
second_failing_drv='/nix/store/qqqq1212121212121212121212121212-nixos-system-98.02.synthetic.drv'
synthetic_current_drv='/nix/store/yyyy8888999900001111222233334444-nixos-system-99.01.synthetic.drv'

mkdir -p "$HOME/.cache/nix/eval-cache-v6"
: >"$report"
: >"$HOME/.cache/nix/eval-cache-marker"
: >"$HOME/.cache/nix/eval-cache-v6/fixture.sqlite"
printf '%s\n' "$synthetic_current_drv" >"$HOME/synthetic-current-drv"
printf 'synthetic apply error references %s\n' "$synthetic_failing_drv" >"$HOME/failure-message.txt"
printf 'synthetic apply error references %s\n' "$second_failing_drv" >"$HOME/second-failure-message.txt"

cat >"$stub_bin/nix" <<'STUB'
#!/usr/bin/env bash
case "${1-}" in
  --version) printf 'nix-version-stub=2.99\n' ;;
  config) printf 'config-args=%s\n' "${*:3}" ;;
  *) printf 'unexpected nix args: %s\n' "$*" >&2; exit 64 ;;
esac
STUB
cat >"$stub_bin/nix-store" <<'STUB'
#!/usr/bin/env bash
printf 'nix-store-query=%s\n' "$*"
STUB
cat >"$stub_bin/ps" <<'STUB'
#!/usr/bin/env bash
printf 'ps-args=%s\n' "$*"
printf 'gc-stub-process pid=4242 command=nix-collect-garbage\n'
STUB
cat >"$stub_bin/sqlite3" <<'STUB'
#!/usr/bin/env bash
printf '%s\n' "$*" >"$HOME/sqlite3-args"
cat "$HOME/synthetic-current-drv"
STUB
chmod +x "$stub_bin/nix" "$stub_bin/nix-store" "$stub_bin/ps" "$stub_bin/sqlite3"

cat >"$fail_bin/nix" <<'STUB'
#!/usr/bin/env bash
case "${1-}" in
  --version) printf 'stub: version probe failed\n' >&2; exit 1 ;;
  config) printf 'stub: config probe failed\n' >&2; exit 1 ;;
  *) printf 'unexpected nix args: %s\n' "$*" >&2; exit 64 ;;
esac
STUB
chmod +x "$fail_bin/nix"

assert_report_contains() { # <label> <literal> [file]
  local file="${3:-$report}"
  if grep -Fq -- "$2" "$file"; then
    assert_pass "$1"
  else
    assert_fail "$1" "not found in $file: $2"
  fi
}

if PATH="$stub_bin:$PATH" "$collector" "$report" "$HOME/failure-message.txt" >"$HOME/collector-stdout" 2>"$HOME/collector-stderr"; then
  assert_pass "collector writes a report"
else
  _rc=$?
  assert_fail "collector writes a report" "rc=$_rc: $(cat "$HOME/collector-stderr")"
fi

assert_report_contains "report contains nix version section" '=== nix version ==='
assert_report_contains "report records the nix version output" 'nix-version-stub=2.99'
assert_report_contains "report contains config section" '=== nix config ==='
assert_report_contains "collector asks nix for the relevant config keys" \
  'config-args=eval-cache keep-derivations keep-outputs min-free max-free'
assert_report_contains "report contains failing derivation section" '=== failing derivation ==='
assert_report_contains "failing derivation comes from the failure message, not a literal" \
  "$synthetic_failing_drv"
assert_report_contains "collector queries the discovered failing derivation" \
  "nix-store-query=-q --hash $synthetic_failing_drv"
assert_report_contains "report contains current generation deriver section" '=== current generation deriver ==='
assert_report_contains "current deriver comes from the eval-cache DB, not a literal" \
  "$synthetic_current_drv"
assert_report_contains "collector queries the discovered current deriver" \
  "nix-store-query=-q --hash $synthetic_current_drv"
assert_report_contains "collector reads drv paths from the eval-cache DB" \
  'SELECT drvPath FROM Attributes' "$HOME/sqlite3-args"
assert_report_contains "collector opens the eval-cache DB fixture" \
  'fixture.sqlite' "$HOME/sqlite3-args"
assert_report_contains "report names the eval-cache DB it read" 'fixture.sqlite'
assert_report_contains "report records eval cache listing" '=== eval cache listing ==='
assert_report_contains "eval cache listing includes entries" 'eval-cache-marker'
assert_report_contains "report records gc processes" '=== gc processes ==='
assert_report_contains "gc process output reaches the report" 'gc-stub-process pid=4242'

second_report="$HOME/apply-failure-second-report.txt"
: >"$second_report"
if PATH="$stub_bin:$PATH" "$collector" "$second_report" "$HOME/second-failure-message.txt" >"$HOME/second-stdout" 2>"$HOME/second-stderr"; then
  assert_pass "collector writes a report for a different failing path"
else
  _rc=$?
  assert_fail "collector writes a report for a different failing path" "rc=$_rc: $(cat "$HOME/second-stderr")"
fi
assert_report_contains "a different failing path still produces useful output" \
  "$second_failing_drv" "$second_report"
assert_report_contains "the different failing path is the one queried" \
  "nix-store-query=-q --hash $second_failing_drv" "$second_report"
assert_report_contains "the other evidence sections survive the different failing path" \
  'gc-stub-process pid=4242' "$second_report"

failing_report="$HOME/apply-failure-failing-probes-report.txt"
: >"$failing_report"
if PATH="$fail_bin:$stub_bin:$PATH" "$collector" "$failing_report" >"$HOME/failing-probes-stdout" 2>"$HOME/failing-probes-stderr"; then
  assert_pass "collector completes when nix probes fail"
else
  _rc=$?
  assert_fail "collector completes when nix probes fail" "rc=$_rc: $(cat "$HOME/failing-probes-stderr")"
fi

assert_report_contains "failed-probe report records nix version failure" \
  'nix version query failed' "$failing_report"
assert_report_contains "failed-probe report records nix config failure" \
  'nix config query failed' "$failing_report"
assert_report_contains "failed-probe report contains nix version section" \
  '=== nix version ===' "$failing_report"
assert_report_contains "failed-probe report contains config section" \
  '=== nix config ===' "$failing_report"
assert_report_contains "failed-probe report contains effective config files section" \
  '=== effective config files ===' "$failing_report"
assert_report_contains "failed-probe report contains failing derivation section" \
  '=== failing derivation ===' "$failing_report"
assert_report_contains "failed-probe report explains the missing failure message" \
  'no failure message supplied; failing derivation not discovered' "$failing_report"
assert_report_contains "failed-probe report contains current generation deriver section" \
  '=== current generation deriver ===' "$failing_report"
assert_report_contains "failed-probe report contains eval cache listing section" \
  '=== eval cache listing ===' "$failing_report"
assert_report_contains "failed-probe report contains gc processes section" \
  '=== gc processes ===' "$failing_report"

if [ -f "$collector" ] &&
  ! grep -q 'safe-rm\|rip\|rm ' "$collector"; then
  assert_pass "collector does not delete"
else
  assert_fail "collector does not delete" "collector is missing or names a deletion command"
fi

finish_tests
