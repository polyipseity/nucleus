#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd -P)"
# shellcheck source=../lib/bash-guard.sh
. "$SCRIPT_DIR/../lib/bash-guard.sh"
bash_guard_require 5 1 collect-apply-failure

output="${1-}"
[ -n "$output" ] || {
  printf 'usage: collect-apply-failure <output-file> [failure-message-file]\n' >&2
  exit 2
}
failure_message="${2-}"

{
  printf '=== nix version ===\n'
  nix --version 2>&1 || printf 'nix version query failed\n'
  printf '\n=== nix config ===\n'
  nix config show eval-cache keep-derivations keep-outputs min-free max-free 2>&1 || printf 'nix config query failed\n'
  printf '\n=== effective config files ===\n'
  for f in /etc/nix/nix.conf /etc/nix/nix.custom.conf; do
    printf -- '--- %s ---\n' "$f"
    if [ -f "$f" ]; then cat "$f"; else printf 'absent\n'; fi
  done

  # WHY: a diagnostic must work for the failure that actually happened, so the
  # failing path comes from the captured message and the current deriver from
  # the eval-cache DB; neither is a literal baked into the collector.
  printf '\n=== failing derivation ===\n'
  failing=''
  if [ -n "$failure_message" ] && [ -f "$failure_message" ]; then
    failing="$(grep -m1 -Eo '/nix/store/[0-9a-z]+[-0-9a-zA-Z._]*\.drv' "$failure_message")" || failing=''
    [ -n "$failing" ] || printf 'no derivation path in failure message: %s\n' "$failure_message"
  elif [ -n "$failure_message" ]; then
    printf 'failure message file not found: %s\n' "$failure_message"
  else
    printf 'no failure message supplied; failing derivation not discovered\n'
  fi
  if [ -n "$failing" ]; then
    printf 'source=failure-message\n'
    printf 'path=%s\n' "$failing"
    if [ -e "$failing" ]; then printf 'present\n'; else printf 'absent\n'; fi
    nix-store -q --hash "$failing" 2>&1 || printf 'nix-store query failed for failing derivation\n'
  fi

  printf '\n=== current generation deriver ===\n'
  current=''
  current_db=''
  sqlite3_available=false
  if command -v sqlite3 >/dev/null; then sqlite3_available=true; fi
  if [ "$sqlite3_available" = false ]; then
    printf 'sqlite3 unavailable; eval-cache deriver not discovered\n'
  else
    for db in "${HOME:?}/.cache/nix"/eval-cache-v*/*.sqlite; do
      [ -f "$db" ] || continue
      result="$(sqlite3 "$db" 'SELECT drvPath FROM Attributes LIMIT 1;' 2>&1)" || {
        printf 'eval-cache query failed for %s: %s\n' "$db" "$result"
        continue
      }
      if [ -n "$result" ]; then
        current="$result"
        current_db="$db"
        break
      fi
    done
    [ -n "$current" ] || printf 'no eval-cache DB deriver found\n'
  fi
  if [ -n "$current" ]; then
    printf 'source=eval-cache-db\n'
    printf 'db=%s\n' "$current_db"
    printf 'path=%s\n' "$current"
    if [ -e "$current" ]; then printf 'present\n'; else printf 'absent\n'; fi
    nix-store -q --hash "$current" 2>&1 || printf 'nix-store query failed for current derivation\n'
  fi

  printf '\n=== eval cache listing ===\n'
  ls -la "${HOME:?}/.cache/nix" 2>&1 || printf 'eval cache directory unavailable\n'
  printf '\n=== gc processes ===\n'
  ps -axo pid=,etime=,time=,command= 2>&1 || printf 'process list unavailable in this context\n'
} >"$output"
