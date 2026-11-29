#!/usr/bin/env bash
# Hermes backup entry point for scheduled tasks and manual use.
set -euo pipefail

SCRIPT_DIR="$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd -P)"
# shellcheck source=../lib/bash-guard.sh
. "$SCRIPT_DIR/../lib/bash-guard.sh"
bash_guard_require 5 1 hermes-backup

usage() {
  printf 'usage: hermes-backup.sh {full|quick}\n' >&2
  exit 2
}

[ "$#" -eq 1 ] || usage
case "$1" in
full | quick) ;;
*) usage ;;
esac

: "${HOME:?HOME must be set}"

if ! hermes_bin="$(command -v hermes)"; then
  printf 'hermes-backup: hermes is not on PATH\n' >&2
  exit 1
fi

if [ "$1" = "quick" ]; then
  # Quick backups stay in HERMES_HOME/state-snapshots under upstream keep 20.
  exec "$hermes_bin" backup --quick
fi

backup_dir="$HOME/data/hermes-agent/backups"
mkdir -p "$backup_dir"
archive="$backup_dir/hermes-backup-full-$(date +%Y%m%d-%H%M%S).zip"
exec "$hermes_bin" backup -o "$archive" -k 3
