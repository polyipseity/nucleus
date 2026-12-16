#!/usr/bin/env bash
# Shared test library: counters, assertions, and color helpers.
# Source this after setting SCRIPT_DIR and/or REPO_ROOT.

# Test state isolation, must run before any service-health.sh sourcing.
# Sets HOME and NUCLEUS_USER_ROOT to a temp dir so that suite code never resolves
# the developer's real state directory.  The USER root honours a pre-set value, so
# a caller's own value is preserved and not overwritten.
init_test_state() {
  local _tmp_home _tmp_nucleus
  _tmp_home="$(mktemp -d)"
  _tmp_nucleus="$_tmp_home/.local/share/nucleus"
  mkdir -p "$_tmp_nucleus/state/service-stats"
  export HOME="$_tmp_home"
  export NUCLEUS_USER_ROOT="$_tmp_nucleus"
  # Prevent the checkout resolution from walking into the real repo tree.
  export NUCLEUS_REPO_ROOT="$_tmp_home/.repo"
  mkdir -p "$_tmp_home/.repo"
}

# Nothing initialises on source, every suite must call init_test_state
# itself BEFORE the first service-health.sh source, or it gets no
# isolation at all. svc-restart has no NUCLEUS_USER_ROOT handling of its own
# and relies on this initialiser alone.

# Console color detection (mirrors nucleus.core.output's palette): NO_COLOR set
# non-empty -> plain; FORCE_COLOR set and != "0" or CLICOLOR_FORCE set
# non-empty -> color; else color only when stdout is a tty ([ -t 1 ]) and
# TERM != dumb. Colors become empty strings when off so assert_* can print
# plain text with plain printf (no escape interpretation).
if [ -n "${NO_COLOR-}" ]; then
  TEST_COLOR=0
elif [ -n "${CLICOLOR_FORCE-}" ] || { [ -n "${FORCE_COLOR-}" ] && [ "$FORCE_COLOR" != "0" ]; }; then
  TEST_COLOR=1
else
  TEST_COLOR=0
  case "${TERM-}" in
  dumb) ;;
  *) [ -t 1 ] && TEST_COLOR=1 ;;
  esac
fi

if [ "$TEST_COLOR" -eq 1 ]; then
  RED='\033[0;31m'
  GREEN='\033[0;32m'
  CYAN='\033[1;36m'
  # shellcheck disable=SC2034 # reason: consumed by sibling test files (gen-completions-tests.sh, nucleus-apps-smoke-tests.sh) via sourcing
  YELLOW='\033[0;33m'
  NC='\033[0m'
else
  RED=''
  GREEN=''
  CYAN=''
  # shellcheck disable=SC2034 # reason: consumed by sibling test files (gen-completions-tests.sh, nucleus-apps-smoke-tests.sh) via sourcing
  YELLOW=''
  NC=''
fi

TESTS_PASSED=0
TESTS_FAILED=0

# Per-assertion timing stays on by default. A step runner hides a passing
# suite's output, so a slow case was invisible until the step hit its ceiling.
# EPOCHREALTIME is a bash 5 feature, already required of every test suite.
# The helper sets a global instead of printing because command substitution
# would isolate its state update in a subshell and every delta would read 0.
_NUCLEUS_TEST_LAST_MS=""
_NUCLEUS_TEST_ELAPSED=0
_nucleus_test_elapsed_ms() {
  local _raw="${EPOCHREALTIME/./}" _now _last="$_NUCLEUS_TEST_LAST_MS"
  _now=$((10#${_raw:0:${#_raw}-3}))
  if [ -z "$_last" ]; then
    _last="$_now"
  fi
  _NUCLEUS_TEST_LAST_MS="$_now"
  _NUCLEUS_TEST_ELAPSED=$((_now - _last))
}

assert_pass() {
  local test_name="$1"
  _nucleus_test_elapsed_ms
  local _elapsed="$_NUCLEUS_TEST_ELAPSED"
  if [ "$TEST_COLOR" -eq 1 ]; then
    printf '%s✓%s %s [%s ms]\n' "$GREEN" "$NC" "$test_name" "$_elapsed"
  else
    printf '✓ %s [%s ms]\n' "$test_name" "$_elapsed"
  fi
  ((++TESTS_PASSED))
}

assert_fail() {
  local test_name="$1"
  local reason="$2"
  _nucleus_test_elapsed_ms
  local _elapsed="$_NUCLEUS_TEST_ELAPSED"
  if [ "$TEST_COLOR" -eq 1 ]; then
    printf '%s✗%s %s: %s [%s ms]\n' "$RED" "$NC" "$test_name" "$reason" "$_elapsed"
  else
    printf '✗ %s: %s [%s ms]\n' "$test_name" "$reason" "$_elapsed"
  fi
  ((++TESTS_FAILED))
}

# assert_elapsed_below <label> <limit_seconds> <elapsed_seconds> <victim_seconds>
#
# Upper bound on a bounded call. A literal band measures the host's scheduler,
# not the bound: under the step runner's parallel fan-out a correctly bounded 2 s
# wait was observed at 9 s. The discriminating question is whether the call
# returned before the thing it bounded would have finished on its own, so
# <victim_seconds> is required and <limit_seconds> may never reach it.
assert_elapsed_below() {
  local label="$1" limit="$2" elapsed="$3" victim="${4:-}"
  if [ -z "$victim" ]; then
    assert_fail "$label" "no victim duration given, so the bound is unprovable"
  elif [ "$limit" -ge "$victim" ]; then
    assert_fail "$label" "limit ${limit}s does not precede the victim's ${victim}s, so a broken bound would pass"
  elif [ "$elapsed" -lt "$limit" ]; then
    assert_pass "$label"
  else
    assert_fail "$label" "took ${elapsed}s, at or past the ${limit}s limit (victim would run ${victim}s)"
  fi
}

# assert_elapsed_at_least <label> <floor_seconds> <elapsed_seconds>
#
# Lower bound: the call had to wait at least <floor_seconds>, so a fast-failing
# probe cannot claim it honoured a timeout.
assert_elapsed_at_least() {
  local label="$1" floor="$2" elapsed="$3"
  if [ "$elapsed" -ge "$floor" ]; then
    assert_pass "$label"
  else
    assert_fail "$label" "returned after ${elapsed}s, before the ${floor}s floor"
  fi
}

# finish_tests: Print the tally and exit with the suite's status. Assertions only
# bump a counter, so a suite that never turns the tally into an exit status reports
# success to the runner, which sees only the exit status, no matter what it
# asserted. Must be the last statement of every suite that sources this library.
#
# There is no skip counter: a case that cannot run on this host asserts the
# host-correct expectation instead of stepping aside, so every case the suite
# claims to cover is a case the suite actually exercised.
#
# The status is computed with `if` rather than `[ … ] && _status=1`: under `set -e`
# a failing && list carries its own status, which would abort the function on the
# very runs that should be tallied. `exit`, not `return`: `return` at a script's
# top level is an error bash reports to stderr and then ignores, so an early-exit
# caller would print the failure and keep running.
finish_tests() {
  local _status=0
  if [ "$TESTS_FAILED" -gt 0 ]; then
    _status=1
    printf '\n%s%d passed, %d failed%s\n' "$RED" "$TESTS_PASSED" "$TESTS_FAILED" "$NC" >&2
  else
    printf '\n%s%d passed%s\n' "$GREEN" "$TESTS_PASSED" "$NC"
  fi
  # Machine-readable tally, asserted by test step 05. A suite that exits without
  # reaching this line cannot prove it ran its assertions, the one failure its
  # exit status alone cannot express.
  printf '# nucleus-tally passed=%d failed=%d\n' \
    "$TESTS_PASSED" "$TESTS_FAILED"
  exit "$_status"
}

# extract_func NAME FILE: print a top-level function definition (opening
# `NAME() {` through the column-0 closing `}`) from a script without executing the
# script body. Lets a suite exercise a script-local function in isolation.
extract_func() {
  awk -v name="$1" '$0 == name "() {" { p = 1 } p { print } p && $0 == "}" { p = 0; exit }' "$2"
}

# user_root_for_home HOME: print the per-user nucleus root for a HOME on this
# platform. Mirrors nucleus.core.roots.user_root, whose default switches on the
# platform: macOS nests the root under Library/Application Support,
# every other POSIX host under .local/share. Suites that seed state for a script
# running against the real platform must resolve the path the same way, or the
# markers they write land where the script never looks.
user_root_for_home() { # <home>
  case "$(uname -s)" in
  Darwin) printf '%s/Library/Application Support/nucleus\n' "$1" ;;
  *) printf '%s/.local/share/nucleus\n' "$1" ;;
  esac
}

# ensure_safe_rm_env: point safe-rm at a scratch trash, so a suite's deletions
# neither land in the operator's Trash nor stop at an interactive "create the
# trash directory?" prompt. A provisioned host routes `rm` through safe-rm
# (file-deletion-safety.instructions.md), every suite in this directory deletes
# temp trees with `rm`, and a prompt on stdout corrupts every assertion that
# compares exact output.
#
# A complete caller-supplied pair is honored as given, which is how the check
# gate passes the operator's real config. A half pair is completed, and the
# supplied half survives: a caller-supplied config without a trash is the broken
# case, because SAFE_RM_TRASH then defaults to $HOME/.Trash, which is absent in
# a test home.
#
# Without safe-rm on PATH there is nothing to point anywhere: `rm` is the plain
# one, it asks no questions and keeps no trash. That is also how the suites run
# in CI, where neither bootstrap nor the test app provides safe-rm, so a missing
# safe-rm is reported in one line and left alone rather than failed.
#
# The trash directory sits in the system temp dir, outside every tree a suite
# deletes: safe-rm moves a deletion into the trash, and moving a directory into
# its own descendant fails, so a trash inside the suite's temp root would break
# that suite's own EXIT-trap cleanup. Nothing removes it afterwards for the same
# class of reason, the trap deletes after the tally and would only re-create and
# refill it; the platform's own temp cleanup is what bounds it. One directory
# serves the whole run, cached in an exported variable, so a child process
# inherits it instead of leaving another one behind.
ensure_safe_rm_env() {
  if ! command -v safe-rm >/dev/null 2>&1; then
    printf '%s: safe-rm not found, deletions run through the plain rm\n' "${0##*/}"
    return 0
  fi
  if [ -n "${SAFE_RM_CONFIG-}" ] && [ -n "${SAFE_RM_TRASH-}" ]; then
    return 0
  fi
  if [ -z "${SAFE_RM_CONFIG-}" ]; then
    local _test_dir
    _test_dir="$(CDPATH='' cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
    # Resolved, not spelled with ..: the exported value is asserted verbatim, and
    # a path that only means the fixture after resolution cannot be checked that way.
    _test_dir="$(CDPATH='' cd -- "$_test_dir/../fixtures/safe-rm" && pwd -P)"
    SAFE_RM_CONFIG="$_test_dir/config"
  fi
  if [ -z "${SAFE_RM_TRASH-}" ]; then
    if [ -z "${_NUCLEUS_TEST_SAFE_RM_TRASH-}" ]; then
      _NUCLEUS_TEST_SAFE_RM_TRASH="$(mktemp -d)"
      export _NUCLEUS_TEST_SAFE_RM_TRASH
    fi
    SAFE_RM_TRASH="$_NUCLEUS_TEST_SAFE_RM_TRASH"
  fi
  export SAFE_RM_CONFIG SAFE_RM_TRASH
}

# The driver nucleus.core.command builds to run a command from a checkout in a
# child interpreter: argv[1] is the src root and argv[2] the command. A suite
# that used to exec a shell forwarder runs the same shape here, so it exercises
# the working tree rather than an installed wrapper.
readonly _NUCLEUS_TEST_COMMAND_DRIVER='import sys
sys.path.insert(0, sys.argv[1])
from importlib import import_module
from nucleus import Invocation
command = sys.argv[2]
raise SystemExit(import_module(f"nucleus_{command}").main(Invocation(command, tuple(sys.argv[3:]), frozenset(), {})))'

_NUCLEUS_TEST_SRC="$(CDPATH='' cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../../src" && pwd -P)"
readonly _NUCLEUS_TEST_SRC

# The argv nucleus_command runs, for a suite that must hand the command to another
# program (a fake terminal) rather than call the shell function itself.
_NUCLEUS_TEST_REPO_ROOT="${_NUCLEUS_TEST_SRC%/*}"
readonly _NUCLEUS_TEST_REPO_ROOT

# The checkout interpreter every suite parses fixtures and drives helpers with.
# WHY uv run --locked: a host interpreter on PATH is not the project environment.
# WHY env -u VIRTUAL_ENV: a hook or activated shell exports one, and uv then warns
# on stderr about the mismatch, which a suite capturing a command's stderr sees.
project_python() {
  env -u VIRTUAL_ENV uv run --locked --project "$_NUCLEUS_TEST_REPO_ROOT" python "$@"
}

readonly -a _NUCLEUS_TEST_COMMAND_ARGV=(project_python -c "$_NUCLEUS_TEST_COMMAND_DRIVER" "$_NUCLEUS_TEST_SRC")

# nucleus_command <command> [args...]: run a nucleus command from this checkout.
# The src path comes from this file, so a suite may still point
# NUCLEUS_REPO_ROOT at a stub registry.
nucleus_command() { # <command> [args...]
  "${_NUCLEUS_TEST_COMMAND_ARGV[@]}" "$@"
}

# A script under test prints by running `nucleus-utils output <verb>`, so a suite
# must resolve that command from this checkout: a bare-name lookup finds the
# profile's copy, which can predate a verb the tree already uses, and a host with
# no provisioned copy resolves nothing at all. The fixture directory below holds
# that one name, and its entry forwards to the same argv nucleus_command runs, so a
# suite exercises the tree's grammar and no second copy of it exists to drift.
#
# WHY a checked-in fixture rather than a generated temporary directory: a suite that
# redirects HOME leaves the host's deletion route without a usable trash (measured:
# safe-rm exits 1 there whatever the prompt is answered), so a generated directory
# could be neither removed nor reported clean on exactly the suites that need the
# fixture most, while a checked-in one leaves nothing to remove. The directory is
# prepended, never PATH: it holds one entry, and the runner it sources is not
# executable, so nothing else can be shadowed.
_NUCLEUS_TEST_UTILS_BIN="$(CDPATH='' cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../fixtures/nucleus-utils" && pwd -P)"
readonly _NUCLEUS_TEST_UTILS_BIN
if [ -d "$_NUCLEUS_TEST_UTILS_BIN" ] && [ "${PATH%%:*}" != "$_NUCLEUS_TEST_UTILS_BIN" ]; then
  PATH="$_NUCLEUS_TEST_UTILS_BIN${PATH:+:$PATH}"
  export PATH
fi

# require_command: Fail the suite when a provisioned prerequisite is missing.
# Skip-guards are banned (tooling-and-validation.instructions.md): a missing tool
# is a suite failure the tally has to record, not a silent pass. finish_tests
# exits, so the call is terminal even from inside a function.
require_command() { # <name> <reason>
  command -v "$1" >/dev/null 2>&1 && return 0
  assert_fail "prerequisite: $1" "$2"
  finish_tests
}

# section; Print a section header to stdout (F3).
section() { printf '\n%s=== [%s] %s ===%s\n' "$CYAN" "$1" "$2" "$NC"; }
