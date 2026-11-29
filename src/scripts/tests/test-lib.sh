#!/usr/bin/env bash
# Test framework library: sources step-runner.sh and sets test defaults.
#
# Guard against re-sourcing: step files source this independently, and a second
# source would overwrite SCRIPT_DIR and REPO_ROOT.
[ -n "${_NUCLEUS_TEST_LIB_SOURCED-}" ] && return
_NUCLEUS_TEST_LIB_SOURCED=1

# WHY: relative to this file, so a standalone step file works without a
# pre-set SCRIPT_DIR.
_self="${BASH_SOURCE[0]:-$0}"
SCRIPT_DIR=$(CDPATH='' cd -- "$(dirname -- "$_self")" && pwd)

NUCLEUS_LIB_DIR="$(CDPATH='' cd -- "$SCRIPT_DIR/../lib" && pwd)"
# shellcheck source=../lib/bash-guard.sh
. "$NUCLEUS_LIB_DIR/bash-guard.sh"
bash_guard_require 5 1 test
# shellcheck source=../lib/lib.sh
. "$NUCLEUS_LIB_DIR/lib.sh"
# shellcheck source=../lib/step-runner.sh
. "$NUCLEUS_LIB_DIR/step-runner.sh"

# WHY: test.sh exports NIX_CONFIG once; never rebuild it here, so the repair's
# retry extends exactly the config the caller chose.
run_nix() {
  run_nix_with_eval_cache_repair "$@"
}

export FAIL_FAST=true
quiet_mode=false
REPO_ROOT=$(derive_repo_root)
cd "$REPO_ROOT" || exit

parse_args() {
  # Mirror the step-runner.sh defaults so run_all_steps' context object has
  # every key bound (test mode never runs online and takes no positional args).
  ONLINE=false
  SCOPED=false
  FULL=false
  HAS_ARGS=false
  POSITIONAL_ARGS=()
  ONLY_STEPS=()
  quiet_mode=false

  while [ "$#" -gt 0 ]; do
    case "$1" in
    -h | --help)
      usage
      exit 0
      ;;
    -q | --quiet)
      # shellcheck disable=SC2034 # reason: consumed by test steps 01, 04, 05 via transitive sourcing
      quiet_mode=true
      shift
      ;;
    --fail-fast)
      export FAIL_FAST=true
      shift
      ;;
    --no-fail-fast)
      export FAIL_FAST=false
      shift
      ;;
    --verbose)
      VERBOSE_IDS=("*")
      shift
      ;;
    --verbose=*)
      VERBOSE_IDS=()
      local _vval="${1#--verbose=}"
      if [ -n "$_vval" ]; then
        local _old_ifs="$IFS"
        IFS=','
        for _part in $_vval; do
          _part="${_part## }"
          _part="${_part%% }"
          if [ -n "$_part" ]; then
            VERBOSE_IDS+=("$_part")
          fi
        done
        IFS="$_old_ifs"
      fi
      shift
      ;;
    --no-verbose)
      VERBOSE_IDS=()
      shift
      ;;
    --only-steps=*)
      ONLY_STEPS=()
      _IFS_SAVE="$IFS"
      IFS=','
      for _id in ${1#--only-steps=}; do
        _id="${_id## }"
        _id="${_id%% }"
        [ -n "$_id" ] || continue
        _duplicate=false
        for _existing in "${ONLY_STEPS[@]}"; do
          [ "$_existing" = "$_id" ] && _duplicate=true && break
        done
        $_duplicate || ONLY_STEPS+=("$_id")
      done
      IFS="$_IFS_SAVE"
      validate_only_steps
      shift
      ;;
    -*)
      error "unsupported argument '$1'"
      usage >&2
      exit 1
      ;;
    *)
      break
      ;;
    esac
  done

  if [ "$#" -gt 0 ]; then
    error "unexpected argument '$1'"
    usage >&2
    exit 1
  fi

  # check-suppress:suppression_doc: notice helper is optional when the freshness lib is not sourced by the caller
  command -v warn_if_bundle_predates_tree >/dev/null 2>&1 && warn_if_bundle_predates_tree
}

cache_file_lists() {
  TEST_NIX_FILES=$(find tests -name '*.nix' -type f ! -name 'lib.nix' -print | filter_gitignored | sort) # ref: allow-and-deny-lists.instructions.md#A6 -- test helper library excluded from namespace of test files; gitignore filter applied on top
  # Self-pruning: the A6 exclusion is stale once tests/lib.nix moves.
  if [ ! -f "tests/lib.nix" ]; then
    error "stale exclusion: tests/lib.nix no longer exists — remove ! -name 'lib.nix' from find"
    return 1
  fi
  # shellcheck disable=SC2034 # reason: consumed by test step 01 (nix-tests) via transitive sourcing
  readarray -t TEST_NIX_FILES_ARR <<<"$TEST_NIX_FILES"
}

# check_suite_tally -- the runner sees only the exit status, so a suite that
# exits early, or calls finish_tests from a branch it never reaches, looks
# exactly like one that passed. A suite that does not source this library has
# no tally and is exempt.
#   $1 = suite path, $2 = capture file, $3 = exit status
check_suite_tally() {
  local _suite="$1" _capture="$2" _status="$3"
  grep -qE '^[[:space:]]*\.[[:space:]].*test-lib\.sh' "$_suite" || return 0
  if [ ! -f "$_capture" ]; then
    printf 'no output captured (exit %s)\n' "$_status"
    return 1
  fi
  # Exactly one tally line: a suite must not be able to report twice, or not at all.
  local _tally _count
  _count=$(grep -c '^# nucleus-tally ' "$_capture" || true)
  if [ "$_count" -eq 0 ]; then
    printf 'crashed before tally (exit %s)\n' "$_status"
    return 1
  fi
  if [ "$_count" -ne 1 ]; then
    printf 'duplicate tally (exit %s, found %s)\n' "$_status" "$_count"
    return 1
  fi
  _tally=$(grep '^# nucleus-tally ' "$_capture") || _tally=""
  local _failed="${_tally##*failed=}"
  _failed="${_failed%% *}"
  if [ "$_failed" -gt 0 ] && [ "$_status" -eq 0 ]; then
    printf 'tally reports %s failed but the suite exited 0\n' "$_failed"
    return 1
  fi
  if [ "$_failed" -eq 0 ] && [ "$_status" -ne 0 ]; then
    printf 'tally reports no failures but the suite exited %s\n' "$_status"
    return 1
  fi
  # A suite that failed on purpose and said so must still be named as failing:
  # the count belongs in the runner's failure list.
  if [ "$_failed" -gt 0 ]; then
    printf 'tally reports %s failed\n' "$_failed"
    return 1
  fi
  return 0
}

preflight_check() {
  require_command nix
  require_command nix-instantiate
  require_command pwsh
  require_command bash
  require_command find
  require_command xargs
  require_command jq
  require_command check-jsonschema
  # WHY: the TypeScript baseline suite calls deno check; skipping that suite
  # would stop enforcing new findings under the test runtime.
  require_command deno
  # WHY: writing-lint-tests.sh runs PEP 723 scripts through uv. Failing here
  # names the missing tool once instead of hiding it in a slow parallel suite.
  require_command uv
  # WHY: the camilladsp heartbeat suite parses YAML fixtures, so declaring it here
  # fails the pipeline once, up front, instead of as one suite among many in step 05.
  # The module probe is a second line because require_command tests command presence only.
  require_command python3
  if ! python3 -c 'import yaml' >/dev/null 2>&1; then
    error "python3 cannot import yaml (PyYAML missing from the test runtime)"
    error "hint: rerun with a runtime that provides PyYAML and bash >= 4, for example:"
    # shellcheck disable=SC2016 # reason: show literal $USER/$PATH in copy-pastable remediation
    error '  PATH="/etc/profiles/per-user/$USER/bin:/run/current-system/sw/bin:$PATH" /run/current-system/sw/bin/bash ./scripts/test.sh'
    die "test preflight failed: python3 cannot import yaml"
  fi
}

usage() {
  usage_std "test.sh" "[-h|--help] [-q|--quiet] [--fail-fast|--no-fail-fast] [--verbose[=<ids>]] [--no-verbose] [--only-steps=<ids>] [--list-steps]" "Run the repository test suite. With --quiet, suppress success/progress output across applicable steps (failures always shown). With --verbose, stream all step output (default: headers + summaries only). --verbose=<ids> streams only the specified comma-separated step IDs. --fail-fast exits immediately on first failure (default); --no-fail-fast accumulates all failures. --only-steps=<ids> runs only the steps with the given comma-separated IDs. --list-steps prints registered step IDs."
}
