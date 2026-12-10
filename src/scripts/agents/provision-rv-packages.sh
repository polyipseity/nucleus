#!/usr/bin/env bash
# Sync rv packages from a committed lockfile.
#
# WHY: a committed lockfile makes apply deterministic. When the lockfile is
# missing, apply generates it and reports that it must be committed. When it is
# present, apply uses --locked and hard-fails on drift.
#
# Usage: provision-rv-packages.sh <project-dir> [rv-bin]
set -euo pipefail

SCRIPT_DIR="$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd -P)"
# shellcheck source=../lib/bash-guard.sh
. "$SCRIPT_DIR/../lib/bash-guard.sh"
bash_guard_require 5 1 provision-rv-packages
# shellcheck source=../lib/lib.sh
. "$SCRIPT_DIR/../lib/lib.sh"

_prv_dir="$1"
_prv_rv_bin="${2:-rv}"
_prv_toml="$_prv_dir/rproject.toml"
_prv_lock="$_prv_dir/rv.lock"

if [ ! -f "$_prv_toml" ]; then
  nucleus-utils output say --label rv "no rv manifest at $_prv_toml; skipping"
  nucleus-utils output 'done' --label rv
  exit 0
fi

if ! command -v "$_prv_rv_bin" >/dev/null 2>&1; then
  nucleus-utils output die --label rv "rv binary not found ($_prv_rv_bin); install rv or provision it before apply" || exit 1
fi

_prv_user_root="$(derive_nucleus_user_root)"
export RV_LIBRARY_DIR="${RV_LIBRARY_DIR:-$_prv_user_root/rv/library}"
mkdir -p "$RV_LIBRARY_DIR"

(
  cd "$_prv_dir"
  if [ ! -f "$_prv_lock" ]; then
    "$_prv_rv_bin" sync
  else
    "$_prv_rv_bin" sync --locked
  fi
)

if [ ! -f "$_prv_lock" ]; then
  nucleus-utils output die --label rv "rv sync completed but rv.lock is still missing at $_prv_lock" || exit 1
fi

if [ "$(<"$_prv_lock" wc -c | tr -d ' ')" -eq 0 ]; then
  nucleus-utils output die --label rv "rv.lock is empty at $_prv_lock" || exit 1
fi

nucleus-utils output say --label rv "synced rv packages for $_prv_dir"
nucleus-utils output 'done' --label rv
