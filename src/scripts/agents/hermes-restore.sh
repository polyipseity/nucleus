#!/usr/bin/env bash
# Restore the newest Hermes full archive, guarded against newer live state.
set -euo pipefail

SCRIPT_DIR="$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd -P)"
# shellcheck source=../lib/bash-guard.sh
. "$SCRIPT_DIR/../lib/bash-guard.sh"
bash_guard_require 5 1 hermes-restore

usage() {
  printf 'usage: hermes-restore.sh [--force]\n' >&2
  exit 2
}

force=false
while [ "$#" -gt 0 ]; do
  case "$1" in
  --force) force=true ;;
  *) usage ;;
  esac
  shift
done

: "${HOME:?HOME must be set}"
backup_dir="$HOME/data/hermes-agent/backups"
newest=""
for archive in "$backup_dir"/hermes-backup-full-*.zip; do
  [ -f "$archive" ] || continue
  if [ -z "$newest" ] || [ "$archive" -nt "$newest" ]; then
    newest="$archive"
  fi
done

if [ -z "$newest" ]; then
  printf 'hermes-restore: no full archive in %s\n' "$backup_dir" >&2
  exit 1
fi

hermes_home="${HERMES_HOME:-$HOME/.hermes}"
state_db="$hermes_home/state.db"
if [ "$force" != true ] && [ -f "$state_db" ] && [ "$state_db" -nt "$newest" ]; then
  printf 'hermes-restore: refusing to import %s because live state.db is newer than the archive; rerun with --force\n' "$newest" >&2
  exit 1
fi

if ! hermes_bin="$(command -v hermes)"; then
  printf 'hermes-restore: hermes is not on PATH\n' >&2
  exit 1
fi

exec "$hermes_bin" import "$newest" --force
