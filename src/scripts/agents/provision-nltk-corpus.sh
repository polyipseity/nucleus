#!/usr/bin/env bash
# Apply-time provisioning of the pinned NLTK cmudict corpus.
#
# WHY curl instead of nltk.download: NLTK's proxied fetch times out on this host
# even though curl succeeds, and the default ~/nltk_data path is not writable by
# sandboxed agents. The archive is verified against the shared pin before it is
# unpacked, and a valid marker makes repeated applies network-free.
#
# Usage: provision-nltk-corpus.sh <nltk-data-dir> <curl-bin> <sha256sum-bin> <unzip-bin> <url> <sha256>
set -euo pipefail

SCRIPT_DIR="$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd -P)"
# shellcheck source=../lib/bash-guard.sh
. "$SCRIPT_DIR/../lib/bash-guard.sh"
bash_guard_require 5 1 provision-nltk-corpus
# shellcheck source=../lib/lib.sh
. "$SCRIPT_DIR/../lib/lib.sh"

_npc_data_dir="$1"
_npc_curl_bin="$2"
_npc_sha256sum_bin="$3"
_npc_unzip_bin="$4"
_npc_url="$5"
_npc_sha256="$6"

_npc_archive="$_npc_data_dir/cmudict.zip"
_npc_corpora_dir="$_npc_data_dir/corpora"
_npc_corpus="$_npc_corpora_dir/cmudict/cmudict"
_npc_marker="$_npc_corpora_dir/cmudict/.nucleus-sha256"

if [ -f "$_npc_corpus" ] && [ -f "$_npc_marker" ] &&
  [ "$(cat "$_npc_marker")" = "$_npc_sha256" ]; then
  say -l nltk "cmudict already provisioned at $_npc_corpora_dir"
  nuc_done -l nltk
  exit 0
fi

mkdir -p "$_npc_corpora_dir"
say -l nltk "fetching pinned cmudict.zip"
"$_npc_curl_bin" --fail --silent --show-error --location --max-time 120 \
  --output "$_npc_archive" "$_npc_url"

_npc_hash_line="$("$_npc_sha256sum_bin" "$_npc_archive")"
_npc_actual_sha256="${_npc_hash_line%% *}"
if [ "$_npc_actual_sha256" != "$_npc_sha256" ]; then
  die -l nltk "cmudict.zip sha256 mismatch: expected $_npc_sha256, got $_npc_actual_sha256"
fi

"$_npc_unzip_bin" -oq "$_npc_archive" -d "$_npc_corpora_dir"
if [ ! -f "$_npc_corpus" ]; then
  die -l nltk "cmudict.zip did not produce corpora/cmudict/cmudict under $_npc_data_dir"
fi
printf '%s\n' "$_npc_sha256" >"$_npc_marker"
say -l nltk "unpacked cmudict under $_npc_corpora_dir"
nuc_done -l nltk
