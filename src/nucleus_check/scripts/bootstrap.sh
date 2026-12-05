# shellcheck shell=bash
# WHY this file rather than a Python literal: the embedded-content policy keeps
# file content in dedicated files, not in a script string literal.
#
# Source one step file and call the function it registers.
# Args: <step file> <repo root> <run cache dir> <function> <wave dir> [<path>...].
# The remaining paths are the caller's positional arguments, which reach the
# step's function after STEP_CTX and fill the file lists, as
# step-runner.sh did with POSITIONAL_ARGS.
# The STEP_CTX values and CACHED_* arrays below are read by the sourced step
# function, which ShellCheck cannot see.
# shellcheck disable=SC2034 # reason: the sourced step function consumes these arrays
set -euo pipefail
step=$1
repo=$2
cache=$3
function=$4
wave=$5
shift 5
has_args=false
if [ "$#" -gt 0 ]; then
  has_args=true
fi
# shellcheck source=/dev/null # reason: the step file is a runtime argument
. "$step"
declare -A STEP_CTX=(
  [HAS_ARGS]="$has_args"
  [REPO_ROOT]="$repo"
  [_wave_tmpdir]="$wave"
  [FAIL_FAST]=false
  [VERBOSE_IDS]=VERBOSE_IDS
  [ONLINE]=false
  [SH_FILES]=SH_FILES
  [PS1_FILES]=PS1_FILES
  [PKR_FILES]=PKR_FILES
  [NIX_FILES]=NIX_FILES
  [CACHED_NIX_FILES]=CACHED_NIX_FILES
  [CACHED_YAML_FILES]=CACHED_YAML_FILES
  [CACHED_JSON_FILES]=CACHED_JSON_FILES
  [CACHED_SHELL_FILES]=CACHED_SHELL_FILES
  [POSITIONAL_ARGS]=POSITIONAL_ARGS
)
VERBOSE_IDS=()
SH_FILES=()
PS1_FILES=()
PKR_FILES=()
NIX_FILES=()
POSITIONAL_ARGS=("$@")
if $has_args; then
  for _file in "$@"; do
    case "$_file" in
    *.sh) SH_FILES+=("$_file") ;;
    *.ps1) PS1_FILES+=("$_file") ;;
    *.pkr.hcl) PKR_FILES+=("$_file") ;;
    *.nix) NIX_FILES+=("$_file") ;;
    esac
  done
fi
mapfile -d '' -t CACHED_NIX_FILES <"$cache/CACHED_NIX_FILES"
mapfile -d '' -t CACHED_YAML_FILES <"$cache/CACHED_YAML_FILES"
mapfile -d '' -t CACHED_JSON_FILES <"$cache/CACHED_JSON_FILES"
mapfile -d '' -t CACHED_SHELL_FILES <"$cache/CACHED_SHELL_FILES"
# WHY the if: step-runner.sh calls the same function as an `if` condition, which
# suspends errexit inside it. A bare call would abort on the first unchecked
# command, so a step that probes an optional path would die before it could
# report its own verdict.
if "$function" STEP_CTX "$@"; then
  :
else
  exit $?
fi
