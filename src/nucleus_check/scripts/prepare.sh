# shellcheck shell=bash
# WHY this file rather than a Python literal: the embedded-content policy keeps
# file content in dedicated files, not in a script string literal.
#
# Build the shared state once, before the first step.
# Args: <checks dir> <run cache dir>.
set -euo pipefail
checks=$1
out=$2
# shellcheck source=/dev/null # reason: the check library is a runtime argument
. "$checks/check-lib.sh"
printf '%s\n' "$(merge_nix_config)" >"$out/NIX_CONFIG"
cache_file_lists
write_list() {
  local name=$1
  local -n values="$name"
  if [ "${#values[@]}" -eq 0 ]; then
    : >"$out/$name"
  else
    printf '%s\0' "${values[@]}" >"$out/$name"
  fi
}
write_list CACHED_NIX_FILES
write_list CACHED_YAML_FILES
write_list CACHED_JSON_FILES
write_list CACHED_SHELL_FILES
