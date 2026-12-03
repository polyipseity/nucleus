#!/usr/bin/env bash
# Sync the rv project library when rv.lock changes.
#
# WHY: unchanged hosts must stay offline at apply time. The stamp records the
# rv.lock hash after a successful sync; a matching stamp skips rv sync.
#
# Usage: provision-rv-lock.sh <rproject-dir> <stamp-file> <sha256sum-bin> [rv-bin]
set -euo pipefail

SCRIPT_DIR="$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd -P)"
# shellcheck source=../lib/bash-guard.sh
. "$SCRIPT_DIR/../lib/bash-guard.sh"
bash_guard_require 5 1 provision-rv-lock
# shellcheck source=../lib/lib.sh
. "$SCRIPT_DIR/../lib/lib.sh"

_prv_dir="$1"
_prv_stamp="$2"
_prv_sha256sum_bin="$3"
_prv_rv_bin="${4:-rv}"

_prv_lock="$_prv_dir/rv.lock"
_prv_toml="$_prv_dir/rproject.toml"

if [ ! -f "$_prv_toml" ]; then
  die -l rv "rproject.toml missing at $_prv_toml"
fi
if [ ! -f "$_prv_lock" ]; then
  die -l rv "rv.lock missing at $_prv_lock; generate it with rv sync in the repo"
fi
if [ ! -s "$_prv_lock" ]; then
  die -l rv "rv.lock empty at $_prv_lock: refusing to sync from an empty lock"
fi

_prv_hash_line="$("$_prv_sha256sum_bin" "$_prv_lock")"
_prv_lock_hash="${_prv_hash_line%% *}"

if [ -f "$_prv_stamp" ] && [ "$(cat "$_prv_stamp")" = "$_prv_lock_hash" ]; then
  say -l rv "rv.lock unchanged, skipping sync"
  nuc_done -l rv
  exit 0
fi

if ! command -v "$_prv_rv_bin" >/dev/null 2>&1; then
  die -l rv "rv binary not found ($_prv_rv_bin); install rv or provision it before apply"
fi

(
  cd "$_prv_dir"
  "$_prv_rv_bin" sync
)

mkdir -p "$(dirname "$_prv_stamp")"
printf '%s\n' "$_prv_lock_hash" >"$_prv_stamp"
say -l rv "synced rv library for $_prv_dir"
nuc_done -l rv
