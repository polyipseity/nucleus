#!/usr/bin/env bash
# Create ~/.agents/skills/ as a real directory, then fill it with one symlink
# per skill subdirectory in the resolved agents overlay, plus any extra skill
# source directory.
set -euo pipefail

SCRIPT_DIR="$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd -P)"
# shellcheck source=../lib/bash-guard.sh
. "$SCRIPT_DIR/../lib/bash-guard.sh"
bash_guard_require 5 1 install-agent-skills
# shellcheck source=../lib/lib.sh
. "$SCRIPT_DIR/../lib/lib.sh"
. "$SCRIPT_DIR/../lib/symlink-convergence.sh"

_ask_repo_root="$1"
_ask_username="$2"
_ask_extra_skills_source="${3:-}"
_ask_nucleus_utils="$4"
# Do not export NUCLEUS_REPO_ROOT when the path is a Nix store snapshot;
# derive_repo_root() falls back to the system repo-root file silently.
if [ -n "$_ask_repo_root" ] && case "$_ask_repo_root" in /nix/store/*) false ;; *) true ;; esac then
  export NUCLEUS_REPO_ROOT="$_ask_repo_root"
fi
# WHY: the skills source is linked into the live checkout, never the store
# snapshot Nix passed, so resolve the root rather than trusting the argument.
_ask_live_repo_root="$(derive_repo_root)"
if ! _ask_skills_source="$("$_ask_nucleus_utils" user-config entry "$_ask_live_repo_root" "$_ask_username" "agents" "skills")"; then
  nucleus-utils output die --label skills "cannot resolve the agents skills overlay source — repo root unavailable (checked NUCLEUS_REPO_ROOT and the system repo-root file)" || exit 1
fi
if [ ! -d "$_ask_skills_source" ]; then
  nucleus-utils output die --label skills "skills source dir not found: $_ask_skills_source" || exit 1
fi

_ask_skills_dir="$HOME/.agents/skills"

# A real directory so fetched ClawHub downloads land outside the tracked tree.
if [ ! -d "$_ask_skills_dir" ]; then
  mkdir -p "$_ask_skills_dir"
  nucleus-utils output say --label skills "created $HOME/.agents/skills"
fi

_nucleus_remove_stale_symlinks \
  "$_ask_nucleus_utils" \
  "$_ask_skills_dir" "$_ask_skills_source" "skills" ""

_nucleus_converge_symlinks \
  "$_ask_nucleus_utils" \
  "$_ask_skills_source" "$_ask_skills_dir" "skills" \
  "-type d" "-d" \
  "is a real directory — if it is a fetched ClawHub download for a skill that has been re-committed, remove it and re-run apply." \
  ""

# Symlink the extra skills when provided, used for the superpowers bundle and
# other externally fetched skills.
if [ -n "$_ask_extra_skills_source" ] && [ -d "$_ask_extra_skills_source" ]; then
  _nucleus_converge_symlinks \
    "$_ask_nucleus_utils" \
    "$_ask_extra_skills_source" "$_ask_skills_dir" "skills" \
    "-type d" "-d" \
    "is a real directory — if it is a fetched skill that has been re-committed, remove it and re-run apply." \
    ""
fi
