#!/usr/bin/env bash
# Unpack the Nix-verified cmudict archive into the managed NLTK_DATA directory.
#
# The archive is a pkgs.fetchurl store path, so the SRI hash is enforced while
# the activation is built. Missing or empty sources and missing corpus bytes
# are hard errors; repeated applies compare a marker instead of unpacking again.
#
# Usage: provision-nltk-corpus.sh <nltk-data-dir> <sha256sum-bin> <unzip-bin> <source-zip>
set -euo pipefail

SCRIPT_DIR="$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd -P)"
# shellcheck source=../lib/bash-guard.sh
. "$SCRIPT_DIR/../lib/bash-guard.sh"
bash_guard_require 5 1 provision-nltk-corpus
# shellcheck source=../lib/lib.sh
. "$SCRIPT_DIR/../lib/lib.sh"

_npc_data_dir="$1"
_npc_sha256sum_bin="$2"
_npc_unzip_bin="$3"
_npc_source="$4"

if [ ! -f "$_npc_source" ]; then
  nucleus-utils output die --label nltk "source missing at $_npc_source: the fetchurl derivation was not realised" || exit 1
fi
if [ ! -s "$_npc_source" ]; then
  nucleus-utils output die --label nltk "source empty at $_npc_source: refusing to unpack an empty artifact" || exit 1
fi

_npc_hash_line="$("$_npc_sha256sum_bin" "$_npc_source")"
_npc_source_hash="${_npc_hash_line%% *}"
_npc_corpora_dir="$_npc_data_dir/corpora"
_npc_corpus="$_npc_corpora_dir/cmudict/cmudict"
_npc_marker="$_npc_corpora_dir/cmudict/.nucleus-sha256"

if [ -s "$_npc_corpus" ] && [ -f "$_npc_marker" ] &&
  [ "$(cat "$_npc_marker")" = "$_npc_source_hash" ]; then
  nucleus-utils output say --label nltk "cmudict already provisioned at $_npc_corpora_dir"
  nucleus-utils output 'done' --label nltk
  exit 0
fi

mkdir -p "$_npc_corpora_dir"
"$_npc_unzip_bin" -oq "$_npc_source" -d "$_npc_corpora_dir"
if [ ! -s "$_npc_corpus" ]; then
  nucleus-utils output die --label nltk "cmudict.zip did not produce corpora/cmudict/cmudict under $_npc_data_dir" || exit 1
fi
printf '%s\n' "$_npc_source_hash" >"$_npc_marker"
nucleus-utils output say --label nltk "unpacked cmudict under $_npc_corpora_dir"
nucleus-utils output 'done' --label nltk
