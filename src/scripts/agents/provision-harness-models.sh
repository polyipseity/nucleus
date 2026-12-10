#!/usr/bin/env bash
# Merge LiteLLM model slots into harness configs named in the registry.
# Args: <python3> <jq> <repo-root> <registry> <host> <home> [master-key-file]
# Exit: non-zero when python, jq, the registry, or the merge tool is missing, when a registry path is absent for the current host, or when the merge fails. A missing config directory is created.
set -euo pipefail

SCRIPT_DIR="$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd -P)"
# shellcheck source=../lib/bash-guard.sh
. "$SCRIPT_DIR/../lib/bash-guard.sh"
bash_guard_require 5 1 provision-harness-models
# shellcheck source=../lib/lib.sh
. "$SCRIPT_DIR/../lib/lib.sh"

_pm_python_bin="$1"
_pm_jq_bin="$2"
_pm_repo_root="$3"
_pm_registry="$4"
_pm_host="$5"
_pm_home="$6"
_pm_master_key_file="${7:-}"

if [ ! -x "$_pm_python_bin" ]; then
  nucleus-utils output die --label harness-models "python interpreter not found: $_pm_python_bin" || exit 1
fi
if [ ! -f "$_pm_registry" ]; then
  nucleus-utils output die --label harness-models "registry not found: $_pm_registry" || exit 1
fi
if [ ! -f "$SCRIPT_DIR/merge-harness-models.py" ]; then
  nucleus-utils output die --label harness-models "merge tool not found: $SCRIPT_DIR/merge-harness-models.py" || exit 1
fi

# shellcheck disable=SC2016 # reason: $home and $host are jq variables bound by --arg
_pm_targets="$("$_pm_jq_bin" -r --arg host "$_pm_host" --arg home "$_pm_home" '
  def expand_home: if startswith("~/") then ($home + "/" + .[2:]) else . end;
  .harnesses[] |
  [.harness, ((if (.path | type) == "object" then (.path[$host] // "") else .path end) | expand_home)] |
  @tsv
' "$_pm_registry")"

_pm_installed=()
while IFS=$'\t' read -r _pm_id _pm_config_file; do
  [ -n "$_pm_id" ] || continue
  if [ -z "$_pm_config_file" ]; then
    nucleus-utils output die --label harness-models "registry has no config path for host '$_pm_host' (harness '$_pm_id')" || exit 1
  fi
  _pm_config_dir="$(dirname -- "$_pm_config_file")"
  # WHY create: the registry row is the declaration of intent, so a missing
  # install directory must not silently downgrade a managed harness into an
  # unmanaged one. The merge writes the minimal owned payload and no stub.
  mkdir -p "$_pm_config_dir"
  _pm_installed+=("$_pm_id")
done <<<"$_pm_targets"

if [ "${#_pm_installed[@]}" -eq 0 ]; then
  nucleus-utils output notice --label harness-models "no installed harness config directories; skipped model provisioning"
  exit 0
fi

_pm_merge_args=(
  "$SCRIPT_DIR/merge-harness-models.py"
  --registry "$_pm_registry"
  --repo-root "$_pm_repo_root"
  --home "$_pm_home"
  --host "$_pm_host"
)
if [ -n "$_pm_master_key_file" ]; then
  _pm_merge_args+=(--litellm-master-key-file "$_pm_master_key_file")
fi
for _pm_id in "${_pm_installed[@]}"; do
  _pm_merge_args+=(--harness "$_pm_id")
done
"$_pm_python_bin" "${_pm_merge_args[@]}"
nucleus-utils output 'done' --label harness-models
