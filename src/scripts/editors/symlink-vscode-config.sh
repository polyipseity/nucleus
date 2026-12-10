#!/usr/bin/env bash
# VS Code config symlinks activation, called by the home-manager entry of the same name.
# Needs the nucleus-utils binary from its last argument for the symlinks verbs.

set -euo pipefail

SCRIPT_DIR="$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd -P)"
# shellcheck source=../lib/bash-guard.sh
. "$SCRIPT_DIR/../lib/bash-guard.sh"
bash_guard_require 5 1 symlink-vscode-config
. "$SCRIPT_DIR/../lib/lib.sh"

_vsym_repo_root="$1"
_vsym_username="$2"
_vsym_stable_base="$3"
_vsym_insiders_base="$4"
_vsym_keybindings_file="$5"
_vsym_chat_language_models_file="$6"
_vsym_jq_bin="$7"
_vsym_nucleus_utils="$8"

# WHY: skip exporting NUCLEUS_REPO_ROOT for a Nix store snapshot. derive_repo_root() falls
# back to the system repo-root file, so config symlinks resolve to the live checkout.
if [ -n "$_vsym_repo_root" ] && case "$_vsym_repo_root" in /nix/store/*) false ;; *) true ;; esac then
  export NUCLEUS_REPO_ROOT="$_vsym_repo_root"
fi
# WHY: the resolvers link into the live checkout, never the store snapshot Nix
# passed, so the root is resolved once here rather than per overlay entry.
_vsym_live_repo_root="$(derive_repo_root)"

# _vsym_resolve <verb> <config> <path>: resolve one overlay source for the user.
_vsym_resolve() {
  "$_vsym_nucleus_utils" user-config "$1" "$_vsym_live_repo_root" "$_vsym_username" "$2" "$3"
}

_vsym_settings="$(_vsym_resolve file vscode settings.json)"
_vsym_mcp="$(_vsym_resolve file vscode mcp.json)"
_vsym_tasks="$(_vsym_resolve file vscode tasks.json)"
_vsym_keybindings="$(_vsym_resolve file vscode "$_vsym_keybindings_file")"
_vsym_chat_lm_repo="$(_vsym_resolve file vscode "$_vsym_chat_language_models_file")"
_vsym_snippets="$(_vsym_resolve entry vscode snippets)"
_vsym_prompts="$(_vsym_resolve entry vscode prompts)"
_vsym_profiles=""
if _vsym_profiles_candidate="$(_vsym_resolve entry vscode profiles 2>/dev/null)"; then
  _vsym_profiles="$_vsym_profiles_candidate"
fi
_vsym_copilot_memories="$(_vsym_resolve entry vscode copilot-memories)"

for _vsym_base_dir in "$_vsym_stable_base" "$_vsym_insiders_base"; do
  "$_vsym_nucleus_utils" symlinks ensure "VS Code" \
    "$_vsym_settings" "$_vsym_base_dir/settings.json"
  "$_vsym_nucleus_utils" symlinks ensure "VS Code" \
    "$_vsym_keybindings" "$_vsym_base_dir/keybindings.json"

  # WHY: chatLanguageModels is merge-copied, not symlinked, so per-machine Ollama entries VS
  # Code adds survive activation while repo-source entries refresh.
  _chat_lm_path="$_vsym_base_dir/chatLanguageModels.json"
  if [ -L "$_chat_lm_path" ]; then
    "$_vsym_nucleus_utils" symlinks unprotect "VS Code" "$_chat_lm_path"
    rm "$_chat_lm_path"
  fi
  if [ -s "$_chat_lm_path" ] 2>/dev/null; then
    # WHY: a corrupt file cannot be merged, so replace it from the repo source, which is
    # authoritative for managed entries. VS Code-added entries there are unrecoverable anyway.
    # shellcheck disable=SC2016 # reason: jq filter body must not be expanded by shell
    if ! "$_vsym_jq_bin" -e . "$_chat_lm_path" >/dev/null 2>&1; then
      warn -l "VS Code" "existing $_chat_lm_path is not valid JSON; replacing from repo source."
      cp "$_vsym_chat_lm_repo" "$_chat_lm_path"
    elif ! "$_vsym_jq_bin" -s \
      '.[0] as $existing | reduce .[1][] as $item ($existing; (map(.name) | index($item.name)) as $idx | if $idx != null then .[$idx] = $item else . + [$item] end)' \
      "$_chat_lm_path" "$_vsym_chat_lm_repo" >"$_chat_lm_path.tmp" 2>"$_chat_lm_path.jqerr"; then
      warn -l "VS Code" "jq merge failed for $_chat_lm_path, keeping existing."
      cat "$_chat_lm_path.jqerr" >&2
      rm -f "$_chat_lm_path.tmp" "$_chat_lm_path.jqerr"
    else
      mv "$_chat_lm_path.tmp" "$_chat_lm_path"
      rm -f "$_chat_lm_path.jqerr"
    fi
  else
    cp "$_vsym_chat_lm_repo" "$_chat_lm_path"
  fi

  "$_vsym_nucleus_utils" symlinks ensure "VS Code" \
    "$_vsym_mcp" "$_vsym_base_dir/mcp.json"
  "$_vsym_nucleus_utils" symlinks ensure "VS Code" \
    "$_vsym_tasks" "$_vsym_base_dir/tasks.json"
  "$_vsym_nucleus_utils" symlinks ensure "VS Code" \
    "$_vsym_snippets" "$_vsym_base_dir/snippets"
  "$_vsym_nucleus_utils" symlinks ensure "VS Code" \
    "$_vsym_prompts" "$_vsym_base_dir/prompts"
  if [ -n "$_vsym_profiles" ] && [ -e "$_vsym_profiles" ]; then
    "$_vsym_nucleus_utils" symlinks ensure "VS Code" \
      "$_vsym_profiles" "$_vsym_base_dir/profiles"
  fi
  # WHY: Copilot Chat buries memories under a deep per-extension subpath; the flat alias
  # keeps the directory easy to navigate.
  "$_vsym_nucleus_utils" symlinks ensure "VS Code" \
    "$_vsym_copilot_memories" \
    "$_vsym_base_dir/globalStorage/github.copilot-chat/memory-tool/memories"
done
