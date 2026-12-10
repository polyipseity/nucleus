#!/usr/bin/env bash
# Btrfs block-level deduplication for /nix/store on NixOS hosts.
# Invoked from scripts/gc.sh during weekly root GC (after nix-collect-garbage).
# $1: resolved duperemove binary.
set -eu

SCRIPT_DIR="$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd -P)"
# shellcheck source=../lib/bash-guard.sh
. "$SCRIPT_DIR/../lib/bash-guard.sh"
bash_guard_require 5 1 duperemove-store
# shellcheck source=../lib/lib.sh
. "$SCRIPT_DIR/../lib/lib.sh"

_dry_run="${NUCLEUS_GC_DRY_RUN:-false}"
_hashfile="/var/lib/duperemove/hashfile"
_duperemove_bin="$1"

if [ "$(uname -s)" != "Linux" ]; then
  exit 0
fi

if [ ! -d /nix/store ]; then
  exit 0
fi

_store_fstype="$(findmnt -n -o FSTYPE -T /nix/store)" || exit 0
if [ "$_store_fstype" != "btrfs" ]; then
  exit 0
fi

if [ ! -x "$_duperemove_bin" ]; then
  nucleus-utils output error "duperemove is required on btrfs NixOS hosts but is not executable at $_duperemove_bin"
  exit 1
fi

if [ "$_dry_run" = true ]; then
  nucleus-utils output dry-run "would run duperemove -dr --hashfile=$_hashfile /nix/store"
  exit 0
fi

mkdir -p "$(dirname "$_hashfile")"
nucleus-utils output say "running duperemove on /nix/store"
"$_duperemove_bin" -dr --hashfile="$_hashfile" /nix/store
