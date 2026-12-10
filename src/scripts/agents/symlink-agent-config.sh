#!/usr/bin/env bash
# Set up ~/.agents/ with per-entry symlinks into the resolved agents overlay.
set -euo pipefail

SCRIPT_DIR="$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd -P)"
# shellcheck source=../lib/bash-guard.sh
. "$SCRIPT_DIR/../lib/bash-guard.sh"
bash_guard_require 5 1 symlink-agent-config
# shellcheck source=../lib/lib.sh
. "$SCRIPT_DIR/../lib/lib.sh"
. "$SCRIPT_DIR/../lib/symlink-convergence.sh"

_as_repo_root="$1"
_as_username="$2"
_as_nucleus_utils="$3"
# WHY: a Nix store snapshot would be a bad NUCLEUS_REPO_ROOT, and
# derive_repo_root() would fall back to the system repo-root file silently.
if [ -n "$_as_repo_root" ] && case "$_as_repo_root" in /nix/store/*) false ;; *) true ;; esac then
  export NUCLEUS_REPO_ROOT="$_as_repo_root"
fi
# WHY: the resolvers link into the live checkout, never the store snapshot Nix
# passed, so the root is resolved once here rather than per overlay entry.
_as_live_repo_root="$(derive_repo_root)"

_as_agents_dir="$HOME/.agents"

if [ ! -d "$_as_agents_dir" ]; then
  mkdir "$_as_agents_dir"
  nucleus-utils output say --label agents-config "created $HOME/.agents"
elif [ -e "$_as_agents_dir" ] && [ ! -d "$_as_agents_dir" ]; then
  nucleus-utils output die --label agents-config "$HOME/.agents exists but is not a directory — remove it and re-run apply." || exit 1
fi

_nucleus_remove_stale_merged_symlinks \
  "$_as_nucleus_utils" \
  "$_as_live_repo_root" \
  "$_as_agents_dir" "$_as_username" "agents" "agents-config" "skills pi-extensions"

_nucleus_converge_merged_config_symlinks \
  "$_as_nucleus_utils" \
  "$_as_live_repo_root" \
  "$_as_username" "agents" "$_as_agents_dir" "agents-config" \
  "" "-e" \
  "is not a managed symlink — merge any wanted content into the source entry and remove it, then re-run apply." \
  "skills pi-extensions"

# WHY resolved here rather than through mkOutOfStoreSymlink: the link has to
# survive the repo root path changing between rebuilds.
mkdir -p "$HOME/.config/opencode"
if ! _as_opencode_source="$("$_as_nucleus_utils" user-config file "$_as_live_repo_root" "$_as_username" "opencode" "opencode.jsonc")"; then
  nucleus-utils output die --label agents-config "cannot resolve the opencode.jsonc overlay source for user '$_as_username' — checked src/users/{$_as_username, default}/opencode/opencode.jsonc" || exit 1
fi
_as_opencode_link="$HOME/.config/opencode/opencode.jsonc"
if [ -L "$_as_opencode_link" ]; then
  if [ "$(readlink "$_as_opencode_link")" != "$_as_opencode_source" ]; then
    rm "$_as_opencode_link"
  fi
elif [ -e "$_as_opencode_link" ]; then
  nucleus-utils output die --label agents-config "$_as_opencode_link exists and is not a managed symlink — remove or back it up, then re-run apply." || exit 1
fi
if [ ! -e "$_as_opencode_link" ]; then
  ln -s "$_as_opencode_source" "$_as_opencode_link"
  nucleus-utils output say --label agents-config "linked $HOME/.config/opencode/opencode.jsonc"
fi
