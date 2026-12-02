#!/usr/bin/env bash
# WHY: the runner prints `no error record` when `BeforeAll` throws, so a
# suite-setup failure is invisible; this suite pins the fix.
# shellcheck source=../test-lib.sh
. "$(CDPATH='' cd -- "$(dirname "${BASH_SOURCE[0]}")/../" && pwd)/test-lib.sh"

REPO_ROOT="$(CDPATH='' cd -- "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd -P)"
STEP_FILE="$REPO_ROOT/src/scripts/tests/test-steps/06-windows-pester.ps1"

ensure_safe_rm_env

test_block_failure_reports_blockfailed_line() {
  local _tmp _runner _fixture _out _exit=0
  _tmp=$(mktemp -d)
  _runner="$_tmp/runner.ps1"
  _fixture="$_tmp/fixture.Tests.ps1"
  # Extract the real runner from the step file, never reimplement it here.
  # CR is stripped first: .gitattributes keeps *.ps1 CRLF, so ^'@$ never matches
  # otherwise; the second sed drops the here-string delimiters so only the
  # program body remains and pwsh executes it.
  tr -d '\r' <"$STEP_FILE" | sed -n "/runnerSource = @'/,/^'@\$/p" | sed '1d;$d' >"$_runner"
  if [ ! -s "$_runner" ]; then
    assert_fail "runner extraction from 06-windows-pester.ps1" "extraction produced an empty $_runner"
  else
    cat >"$_fixture" <<'EOF'
Describe 'block failure fixture' {
  BeforeAll { throw 'BLOCKFIXTURE-MESSAGE' }
  It 'never runs' { $true | Should -Be $true }
}
EOF
    _out=$(pwsh -NoLogo -NoProfile -NonInteractive -File "$_runner" -SuitePath "$_fixture" -TimeoutSeconds 120 2>&1) || _exit=$?
    if [ "$_exit" -ne 1 ]; then
      assert_fail "a BeforeAll throw prints nucleus-pester blockfailed with the thrown message" "exit=$_exit output=[$_out]"
    elif ! printf '%s\n' "$_out" | grep -qF 'blockfailed:'; then
      assert_fail "a BeforeAll throw prints nucleus-pester blockfailed with the thrown message" "no blockfailed: line, exit=$_exit output=[$_out]"
    elif ! printf '%s\n' "$_out" | grep -qF 'BLOCKFIXTURE-MESSAGE'; then
      assert_fail "a BeforeAll throw prints nucleus-pester blockfailed with the thrown message" "thrown message missing, exit=$_exit output=[$_out]"
    else
      assert_pass "a BeforeAll throw prints nucleus-pester blockfailed with the thrown message"
    fi
  fi
  # Explicit removal at the end instead of an EXIT trap: _tmp is local to this
  # function, so a trap would expand it after the function returns and remove nothing.
  rm -rf "$_tmp"
}

test_block_failure_reports_blockfailed_line

test_hanging_suite_fails_fast_and_names_its_file() {
  local _tmp _runner _fixture _out _exit=0 _start _end
  _tmp=$(mktemp -d)
  _runner="$_tmp/runner.ps1"
  _fixture="$_tmp/hanging.Tests.ps1"
  tr -d '\r' <"$STEP_FILE" | sed -n "/runnerSource = @'/,/^'@\$/p" | sed '1d;$d' >"$_runner"
  cat >"$_fixture" <<'EOF'
Describe 'hanging fixture' {
  It 'never finishes' { Start-Sleep -Seconds 30 }
}
EOF
  _start=$(date +%s)
  _out=$(perl -e 'alarm 30; exec @ARGV' pwsh -NoLogo -NoProfile -NonInteractive \
    -File "$_runner" -SuitePath "$_fixture" -TimeoutSeconds 2 2>&1) || _exit=$?
  _end=$(date +%s)
  if [ "$_exit" -ne 1 ]; then
    assert_fail "a hanging suite times out, names its file, and prints its timing" "exit=$_exit output=[$_out]"
  elif [ "$((_end - _start))" -ge 20 ]; then
    assert_fail "a hanging suite times out, names its file, and prints its timing" "ran $((_end - _start))s, so the 2s bound did not fire: $_out"
  elif ! printf '%s\n' "$_out" | grep -qF "nucleus-pester timeout: $_fixture"; then
    assert_fail "a hanging suite times out, names its file, and prints its timing" "no timeout line with the file name: $_out"
  elif ! printf '%s\n' "$_out" | grep -qE '^nucleus-pester timing: .+ [0-9]+ms$'; then
    assert_fail "a hanging suite times out, names its file, and prints its timing" "no timing line: $_out"
  else
    assert_pass "a hanging suite times out, names its file, and prints its timing"
  fi
  rm -rf "$_tmp"
}

test_hanging_suite_fails_fast_and_names_its_file

test_runner_timeout_is_single_sourced() {
  local _out
  # shellcheck disable=SC2016 # reason: grep -F matches the literal dollar sign in the step file
  if ! grep -qF '$SuiteTimeoutSeconds' "$STEP_FILE"; then
    assert_fail "06-windows-pester declares one SuiteTimeoutSeconds and passes it to the child runner" "missing \$SuiteTimeoutSeconds in $STEP_FILE"
    return
  fi
  # The extracted runner invocation must forward the bound; grepping the step file
  # keeps the plumbing from being dropped during a refactor.
  _out=$(grep -nF -- '-TimeoutSeconds' "$STEP_FILE" || true)
  if [ -z "$_out" ]; then
    assert_fail "06-windows-pester declares one SuiteTimeoutSeconds and passes it to the child runner" "missing -TimeoutSeconds argument in $STEP_FILE"
    return
  fi
  # shellcheck disable=SC2016 # reason: grep -F matches the literal dollar sign in the step file
  if ! grep -qF '($SuiteTimeoutSeconds + 120) * 1000' "$STEP_FILE"; then
    assert_fail "06-windows-pester declares one SuiteTimeoutSeconds and passes it to the child runner" "outer bound is not derived from \$SuiteTimeoutSeconds"
    return
  fi
  assert_pass "06-windows-pester declares one SuiteTimeoutSeconds and passes it to the child runner"
}

test_runner_timeout_is_single_sourced
finish_tests
