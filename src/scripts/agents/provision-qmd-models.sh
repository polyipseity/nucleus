#!/usr/bin/env bash
# Copy the qmd GGUF files pinned in the lockfile's `qmd` section into
# <nucleus USER root>/models/qmd.
#
# The files are pkgs.fetchurl derivations, so Nix verifies the SRI hashes while
# building the activation. This script only deploys and asserts the bytes are
# present at both ends. A missing or empty artifact is a hard error, never a
# warning and never a fallback to a runtime download.
#
# Usage: provision-qmd-models.sh <model-dir> <sha256sum-bin> <jq-bin> <models-json>
#   models-json: [{"file": "<name>", "source": "<store path>"}, ...]

set -euo pipefail

SCRIPT_DIR="$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd -P)"
# shellcheck source=../lib/bash-guard.sh
. "$SCRIPT_DIR/../lib/bash-guard.sh"
bash_guard_require 5 1 provision-qmd-models
# shellcheck source=../lib/lib.sh
. "$SCRIPT_DIR/../lib/lib.sh"

_qpm_model_dir="$1"
_qpm_sha256sum_bin="$2"
_qpm_jq_bin="$3"
_qpm_models_json="$4"

mkdir -p "$_qpm_model_dir"

_qpm_hash_of() {
  "$_qpm_sha256sum_bin" "$1" | cut -d' ' -f1
}

# WHY: mapfile plus a loop, not a pipe into `while read`: the loop body runs in
# the current shell, so `die` stops the activation instead of a subshell.
# shellcheck disable=SC2016 # reason: the jq program is single-quoted on purpose
mapfile -t _qpm_entries < <(printf '%s' "$_qpm_models_json" | "$_qpm_jq_bin" -r '.[] | [.file, .source] | @tsv')

for _qpm_entry in "${_qpm_entries[@]}"; do
  _qpm_file="${_qpm_entry%%	*}"
  _qpm_source="${_qpm_entry#*	}"

  if [ ! -f "$_qpm_source" ]; then
    nucleus-utils output die --label qmd "model source missing at $_qpm_source: the fetchurl derivation was not realised" || exit 1
  fi
  if [ ! -s "$_qpm_source" ]; then
    nucleus-utils output die --label qmd "model source empty at $_qpm_source: refusing to deploy an empty artifact" || exit 1
  fi

  _qpm_target="$_qpm_model_dir/$_qpm_file"
  if [ -f "$_qpm_target" ] && [ "$(_qpm_hash_of "$_qpm_target")" = "$(_qpm_hash_of "$_qpm_source")" ]; then
    nucleus-utils output say --label qmd "$_qpm_file already current"
    continue
  fi

  install -m 644 "$_qpm_source" "$_qpm_target"
  if [ ! -s "$_qpm_target" ]; then
    nucleus-utils output die --label qmd "deployed model empty at $_qpm_target: refusing to finish with an empty artifact" || exit 1
  fi
  nucleus-utils output say --label qmd "deployed $_qpm_file"
done

nucleus-utils output 'done' --label qmd
