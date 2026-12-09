#!/usr/bin/env bash
# Test: Invoke-NucleusPythonHandover is the one bridge from a checkout to a
# Python nucleus command, and its two callers need opposite endings. A script
# entry point wants the process to end with the command's exit code; the managed
# PowerShell profile runs its wrappers inside the user's live session, where an
# ended process closes the terminal, so it needs the code back and the prompt
# returned. This suite pins both halves of that contract, and pins that the
# profile never takes the exiting half.
#
# The interpreter is a stand-in: it answers the 3.14 version probe and then
# exits 7, so the code under test is distinguishable from every failure the
# helper itself can produce.
set -euo pipefail

SCRIPT_DIR="$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd -P)"
# shellcheck source=./test-lib.sh
. "$SCRIPT_DIR/test-lib.sh"

REPO_ROOT="$(CDPATH='' cd -- "$SCRIPT_DIR/../.." && pwd -P)"
PROFILE="$REPO_ROOT/src/scripts/shell/profile.ps1"
HANDOVER="$REPO_ROOT/src/scripts/lib/python-handover.ps1"

require_command pwsh "pwsh executes the handover helper"

_pwsh="$(command -v pwsh)"
_tmp="$(mktemp -d)"
trap 'rm -rf "$_tmp"' EXIT

# The stand-in interpreter: the probe the helper runs asks for sys.version_info,
# every other invocation is the command itself and exits 7.
_stub_dir="$_tmp/stub"
mkdir -p "$_stub_dir"
cat >"$_stub_dir/python3.14" <<'STUB'
#!/bin/sh
case "$2" in
*version_info*) exit 0 ;;
esac
exit 7
STUB
chmod +x "$_stub_dir/python3.14"
# A directory with nothing in it, for the case that needs neither interpreter
# nor uv.
_empty_dir="$_tmp/empty"
mkdir -p "$_empty_dir"

# Outputs of run_handover: the child's exit status and its stdout.
_status=0
_out=""

# run_handover PATH SCRIPT: run SCRIPT, whose text follows as the heredoc on
# standard input, with PATH replaced. The caller sets $ErrorActionPreference as
# src/hosts/Windows/apply.ps1 and the profile do, so a Write-Error without an
# explicit action would abort the script instead of reporting.
run_handover() { # <path> <script>
  local _path="$1"
  local _script="$_tmp/case.ps1"
  printf '%s\n' "$2" >"$_script"
  _status=0
  _out="$(PATH="$_path" "$_pwsh" -NoProfile -NonInteractive -File "$_script" 2>"$_tmp/err")" ||
    _status=$?
}

# 1. -NoExit returns to the caller with the command's code in $LASTEXITCODE.
run_handover "$_stub_dir:$PATH" "$(
  cat <<EOF
\$ErrorActionPreference = 'Stop'
\$PSStyle.OutputRendering = 'PlainText'
. '$HANDOVER'
Invoke-NucleusPythonHandover -Command 'gc' -Module 'nucleus_gc' -RepoRoot '$REPO_ROOT' -Arguments @('--help') -NoExit
Write-Output "marker=\$LASTEXITCODE"
EOF
)"
if [ "$_status" -eq 0 ] && [ "$_out" = "marker=7" ]; then
  assert_pass "handover -NoExit returns the command's code to the caller"
else
  assert_fail "handover -NoExit returns the command's code to the caller" \
    "status=$_status out=${_out:-<empty>} err=$(tr '\n' ' ' <"$_tmp/err")"
fi

# 2. Without -NoExit the process ends with that code, which is what a script
#    entry point needs and what the profile must never get.
run_handover "$_stub_dir:$PATH" "$(
  cat <<EOF
\$ErrorActionPreference = 'Stop'
\$PSStyle.OutputRendering = 'PlainText'
. '$HANDOVER'
Invoke-NucleusPythonHandover -Command 'gc' -Module 'nucleus_gc' -RepoRoot '$REPO_ROOT' -Arguments @('--help')
Write-Output 'marker=after'
EOF
)"
if [ "$_status" -eq 7 ] && [ -z "$_out" ]; then
  assert_pass "handover without -NoExit ends the process with the command's code"
else
  assert_fail "handover without -NoExit ends the process with the command's code" \
    "status=$_status out=${_out:-<empty>} err=$(tr '\n' ' ' <"$_tmp/err")"
fi

# 3. With neither interpreter nor uv, -NoExit still returns, reports both
#    requirements, and leaves the failure code behind.
run_handover "$_empty_dir" "$(
  cat <<EOF
\$ErrorActionPreference = 'Stop'
\$PSStyle.OutputRendering = 'PlainText'
. '$HANDOVER'
Invoke-NucleusPythonHandover -Command 'gc' -Module 'nucleus_gc' -RepoRoot '$REPO_ROOT' -Arguments @() -NoExit
Write-Output "marker=\$LASTEXITCODE"
EOF
)"
# WHY the reflow: the child formats an ErrorRecord to the console width and
# prefixes each continuation line with a gutter, so the sentence never arrives
# as one string.
_err_flat="$(sed -E 's/^[[:space:]]*\|[[:space:]]*/ /' "$_tmp/err" | tr '\n' ' ' | tr -s ' ')"
if [ "$_status" -eq 0 ] && [ "$_out" = "marker=1" ] &&
  grep -qF 'needs Python 3.14 or newer, and uv is not available either' <<<"$_err_flat" &&
  grep -qF 'hint: install Python 3.14 or uv, then re-run this script.' <<<"$_err_flat"; then
  assert_pass "handover -NoExit reports a missing interpreter and returns 1"
else
  assert_fail "handover -NoExit reports a missing interpreter and returns 1" \
    "status=$_status out=${_out:-<empty>} err=$(tr '\n' ' ' <"$_tmp/err")"
fi

# 4. Every handover call in the managed profile must take the returning half.
#    WHY a text check: the call sites sit in an `if ($IsWindows)` block that is
#    inert on the POSIX hosts this suite runs on, so no runtime probe exists;
#    the match is exact (a call line's trailing argument), the failure names the
#    counts, and nothing else reads these lines.
_calls="$(grep -c 'Invoke-NucleusPythonHandover -Command' "$PROFILE" || true)"
_returning="$(grep -c 'Invoke-NucleusPythonHandover -Command.*-NoExit[[:space:]]*$' "$PROFILE" || true)"
if [ "$_calls" -gt 0 ] && [ "$_calls" -eq "$_returning" ]; then
  assert_pass "profile.ps1: every handover call passes -NoExit ($_calls calls)"
else
  assert_fail "profile.ps1: every handover call passes -NoExit" \
    "$_calls call(s), $_returning with -NoExit"
fi

# 5. Every module the profile hands over to exists, so a renamed package fails
#    here instead of shipping a broken window to the host this suite cannot run
#    on. The profile keeps one -Module per wrapper, so every name is read.
_missing=""
_modules="$(grep -oE "Invoke-NucleusPythonCommand .*-Module '[a-z_]+'" "$PROFILE" |
  sed -E "s/.*-Module '([a-z_]+)'.*/\1/")"
for _module in $_modules; do
  [ -f "$REPO_ROOT/src/$_module/__init__.py" ] || _missing="$_missing $_module"
done
if [ -n "$_modules" ] && [ -z "$_missing" ]; then
  assert_pass "profile.ps1: every handover module exists under src/"
else
  assert_fail "profile.ps1: every handover module exists under src/" \
    "read [$(printf '%s' "$_modules" | tr '\n' ' ')] missing:${_missing:-none}"
fi

finish_tests
