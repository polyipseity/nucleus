#!/usr/bin/env bash
# shellcheck source=../test-lib.sh
. "$(CDPATH='' cd -- "$(dirname "${BASH_SOURCE[0]}")" && pwd)/../test-lib.sh"
bash_guard_require 5 1 test

# WHY darwin 1.5x: Ubuntu 435.070 s, macOS killed at 600.525 s (NUCLEUS_STEP_TIMEOUT=600);
# macOS step 2 PSSA green at 368.103 s. Multiplier is darwin-only because Linux is under 600 s.
register_step "script-and-framework-tests" "Script and framework tests" run_script_and_framework_tests any any none 1.5 darwin

# Discover tests/scripts/**/*-tests.{sh,ps1} in stable order: priority framework
# suites first (both twins), then everything else lexicographically. Excludes
# suites wired to other test steps; the excluded names strip per extension, so
# the one list below covers both globs and mirrors the Windows twin's
# $excludeNames.
_discover_script_tests() {
  local _test_dir="$1"
  local -a _all=() _ordered=() _seen=()
  local _f _base _priority

  while IFS= read -r -d '' _f; do
    _all+=("$_f")
  done < <(find "$_test_dir" -type f \( -name '*-tests.sh' -o -name '*-tests.ps1' \) -print0 | LC_ALL=C sort -z)

  for _priority in step-runner-unit-tests test-lib-unit-tests deny-list-tests; do
    for _f in "${_all[@]}"; do
      _base="$(basename "$_f")"
      if [ "$_base" = "${_priority}.sh" ] || [ "$_base" = "${_priority}.ps1" ]; then
        _ordered+=("$_f")
        _seen+=("$_f")
      fi
    done
  done

  for _f in "${_all[@]}"; do
    case "$_f" in
    *.ps1) _base="$(basename "$_f" .ps1)" ;;
    *) _base="$(basename "$_f" .sh)" ;;
    esac
    case "$_base" in
    nix-test-eval-tests) continue ;;
    esac
    local _already=false
    for _seen_f in "${_seen[@]}"; do
      if [ "$_seen_f" = "$_f" ]; then
        _already=true
        break
      fi
    done
    if ! $_already; then
      _ordered+=("$_f")
    fi
  done

  printf '%s\0' "${_ordered[@]}"
}

_is_priority_script_test() {
  local _base
  _base="$(basename "$1")"
  case "$_base" in
  *.ps1) _base="${_base%.ps1}" ;;
  *) _base="${_base%.sh}" ;;
  esac
  case "$_base" in
  step-runner-unit-tests | test-lib-unit-tests | deny-list-tests) return 0 ;;
  *) return 1 ;;
  esac
}

_run_script_test() {
  local _script="$1"
  local _capture _status=0 _reason=""
  _capture=$(mktemp) || {
    error "failed to create capture file"
    return 1
  }

  # Captured rather than streamed, so the tally can be checked and so a failing
  # suite is not run a second time just to show the output quiet mode suppressed.
  if [ "$(basename "$_script")" = "nucleus-apps-smoke-tests.sh" ]; then
    nucleus_nix_locked bash "$_script" >"$_capture" 2>&1 || _status=$?
  elif [ "${_script##*.}" = "ps1" ]; then
    pwsh -NoProfile -File "$_script" >"$_capture" 2>&1 || _status=$?
  else
    bash "$_script" >"$_capture" 2>&1 || _status=$?
  fi

  if [ "$quiet_mode" != true ] || [ "$_status" -ne 0 ]; then
    cat "$_capture"
  fi

  if ! _reason=$(check_suite_tally "$_script" "$_capture" "$_status"); then
    if [ "$quiet_mode" = true ] && [ "$_status" -eq 0 ]; then
      cat "$_capture"
    fi
    error "FAILED script tests: $(basename "$_script") — $_reason"
    if [ -s "$_capture" ]; then
      local _lines
      _lines=$(wc -l <"$_capture" | tr -d ' ')
      if [ "$_lines" -le 40 ]; then
        sed 's/^/  | /' "$_capture" >&2
      else
        head -n 20 "$_capture" | sed 's/^/  | /' >&2
        printf '  | ...\n' >&2
        tail -n 20 "$_capture" | sed 's/^/  | /' >&2
      fi
    fi
    _status=1
  fi

  rm -f "$_capture"
  return "$_status"
}

_run_parallel_script_tests() {
  local _repo_root="$1" _timing_list="$2"
  shift 2
  local -a _scripts=("$@")
  local _capture_dir _failed_list _script _capture_file _status _reason _ms_pair _exit_code=0

  if [ "${#_scripts[@]}" -eq 0 ]; then
    return 0
  fi

  _capture_dir=$(mktemp -d) || {
    error "failed to create capture dir"
    return 1
  }
  _failed_list=$(mktemp) || {
    error "failed to create failed list"
    rm -rf "$_capture_dir"
    return 1
  }

  for _script in "${_scripts[@]}"; do
    say "running $(basename "$_script")"
  done

  # shellcheck disable=SC2016 # reason: $1-$4 are bash -c positional params, not shell expansion
  # WHY bash rather than sh: the job sources step-runner.sh, a bash library
  # (BASH_SOURCE, declare, local -n); where sh is dash the source dies with
  # "Bad substitution" and the shared millisecond clock never loads.
  printf '%s\0' "${_scripts[@]}" | xargs -0 -P "$PARALLEL_JOBS" -I{} bash -c '
    script="$1"
    capture_dir="$2"
    repo_root="$3"
    quiet_mode="$4"
    base=$(basename "$script")
    capture_file="$capture_dir/$base.out"
    # Sourced once for the shared millisecond clock; the run_one source below
    # is a no-op under the runner re-source guard.
    . "$repo_root/src/scripts/lib/step-runner.sh"
    run_one() {
      if [ "$base" = "nucleus-apps-smoke-tests.sh" ]; then
        . "$repo_root/src/scripts/lib/step-runner.sh"
        if [ "$quiet_mode" = true ]; then
          nucleus_nix_locked bash "$script"
        else
          nucleus_nix_locked bash "$script"
        fi
      elif [ "${base##*.}" = "ps1" ]; then
        pwsh -NoProfile -File "$script"
      elif [ "$quiet_mode" = true ]; then
        bash "$script"
      else
        bash "$script"
      fi
    }
    _rc=0
    _start_ms=$(_step_now_ms)
    run_one >"$capture_file" 2>&1 || _rc=$?
    _end_ms=$(_step_now_ms)
    printf '%s' "$_rc" >"$capture_dir/$base.rc"
    printf "%s %s\n" "$_start_ms" "$_end_ms" >"$capture_dir/$base.ms"
  ' _ {} "$_capture_dir" "$_repo_root" "$quiet_mode"

  for _script in "${_scripts[@]}"; do
    _capture_file="$_capture_dir/$(basename "$_script").out"
    _status=0
    _reason=""
    if [ -f "$_capture_dir/$(basename "$_script").rc" ]; then
      _status=$(cat "$_capture_dir/$(basename "$_script").rc")
    fi
    # Judged here rather than inside the xargs job: this runs in the step's own
    # shell, where the tally checker is defined, and it leaves the parallel job
    # one job, run the suite and record its status.
    if ! _reason=$(check_suite_tally "$_script" "$_capture_file" "$_status"); then
      printf '%s (%s)\n' "$_script" "$_reason" >>"$_failed_list"
      if [ -s "$_capture_file" ]; then
        tail -n 20 "$_capture_file" | sed 's/^/  | /' >>"$_failed_list"
      fi
    elif [ "$_status" -ne 0 ]; then
      printf '%s (exit %s)\n' "$_script" "$_status" >>"$_failed_list"
      if [ -s "$_capture_file" ]; then
        tail -n 20 "$_capture_file" | sed 's/^/  | /' >>"$_failed_list"
      fi
    fi
    if [ -f "$_capture_dir/$(basename "$_script").ms" ]; then
      _ms_pair=$(cat "$_capture_dir/$(basename "$_script").ms")
      printf '%s %s\n' "$_ms_pair" "$(basename "$_script")" >>"$_timing_list"
    fi
    if [ -f "$_capture_file" ]; then
      cat "$_capture_file"
    fi
  done

  # Informational only: the table never feeds the exit code or the failure list.
  if [ -s "$_timing_list" ]; then
    say "suite wall times (slowest first):"
    LC_ALL=C awk '{ printf "%6.1f s  %s\n", ($2 - $1) / 1000, $3 }' "$_timing_list" | LC_ALL=C sort -rn
  fi

  if [ -s "$_failed_list" ]; then
    error "FAILED script tests:"
    cat "$_failed_list" >&2
    _exit_code=1
  fi

  rm -rf "$_capture_dir"
  rm -f "$_failed_list"
  return "$_exit_code"
}

run_script_and_framework_tests() {
  local -n ctx="$1"
  local _has_args="${ctx[HAS_ARGS]}" _repo_root="${ctx[REPO_ROOT]}"
  shift
  local _exit_code=0
  local _test_dir="$_repo_root/tests/scripts"
  local -a _all_scripts=() _priority_scripts=() _parallel_scripts=()
  local _test_script _timing_list _start_ms _end_ms

  # WHY: step 4 provisions CI sops material at file top level and exports
  # NUCLEUS_MACHINE_AGE_KEY_FILE and NUCLEUS_SOPS_NIX_FILE in the parent process;
  # step-runner sources step files in the parent so step 5 inherits them and
  # breaks the step-runner-unit-tests.ps1 "prerequisite posix root" assertion,
  # which expects the documented root when no override is in effect.
  unset NUCLEUS_MACHINE_AGE_KEY_FILE NUCLEUS_SOPS_NIX_FILE

  while IFS= read -r -d '' _test_script; do
    [ -n "$_test_script" ] || continue
    _all_scripts+=("$_test_script")
  done < <(_discover_script_tests "$_test_dir")

  for _test_script in "${_all_scripts[@]}"; do
    if _is_priority_script_test "$_test_script"; then
      _priority_scripts+=("$_test_script")
    else
      _parallel_scripts+=("$_test_script")
    fi
  done

  say "--- discovered script tests ---"

  _timing_list=$(mktemp) || {
    error "failed to create timing list"
    return 1
  }

  for _test_script in "${_priority_scripts[@]}"; do
    say "running $(basename "$_test_script")"
    _start_ms=$(_step_now_ms)
    if ! _run_script_test "$_test_script"; then
      _exit_code=1
    fi
    _end_ms=$(_step_now_ms)
    printf '%s %s %s\n' "$_start_ms" "$_end_ms" "$(basename "$_test_script")" >>"$_timing_list"
  done

  if ! _run_parallel_script_tests "$_repo_root" "$_timing_list" "${_parallel_scripts[@]}"; then
    _exit_code=1
  fi

  rm -f "$_timing_list"
  return "$_exit_code"
}
