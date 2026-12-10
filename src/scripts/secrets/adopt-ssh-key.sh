#!/usr/bin/env bash
# Track the fingerprint of the managed personal SSH public key in
# $NUCLEUS_USER_ROOT/managed-ssh-keys and flush the agent when it changes, which
# is how a key rotated in the SOPS secret reaches new connections.

set -euo pipefail

SCRIPT_DIR="$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd -P)"
# shellcheck source=../lib/bash-guard.sh
. "$SCRIPT_DIR/../lib/bash-guard.sh"
bash_guard_require 5 1 adopt-ssh-key
# shellcheck source=../lib/lib.sh
. "$SCRIPT_DIR/../lib/lib.sh"

_ssh_pub_path="$1"
_ssh_keygen_bin="$2"
_ssh_add_bin="$3"

nucleus_config_dir="$NUCLEUS_USER_ROOT"
managed_ssh_manifest="$nucleus_config_dir/managed-ssh-keys"

if [ ! -f "$_ssh_pub_path" ]; then
  # Not a hard error: sops-nix reports its own materialization failure, and
  # warning here keeps this activation from masking it with another message.
  nucleus-utils output warn --label secrets "managed SSH public key not found at '$_ssh_pub_path'; skipping fingerprint adoption."
else
  # check-suppress:suppression_doc: SSH public key may not exist yet on first provision; ssh-keygen -lf exits 1 for missing/invalid keys.
  new_fingerprint="$("$_ssh_keygen_bin" -lf "$_ssh_pub_path" | /usr/bin/awk '{print $2}')" || true

  if [ -z "$new_fingerprint" ]; then
    nucleus-utils output warn --label secrets "could not extract fingerprint from '$_ssh_pub_path'; skipping adoption."
  else
    old_fingerprint=""
    if [ -f "$managed_ssh_manifest" ]; then
      old_fingerprint="$(cat "$managed_ssh_manifest")" || old_fingerprint=""
    fi

    if [ "$old_fingerprint" != "$new_fingerprint" ]; then
      # Flush the agent so stale key material is cleared. The guard deliberately
      # omits `[ -n "$old_fingerprint" ]` so first provision, where the manifest
      # is absent and the value is empty, still evicts a pre-placed key.
      # AddKeysToAgent=yes in the SSH config re-loads the new key on the next
      # outbound connection.
      nucleus-utils output warn --label secrets "managed SSH key fingerprint changed ($old_fingerprint -> $new_fingerprint); flushing SSH agent."
      # check-suppress:suppression_doc: ssh-add -D fails when no agent is running; benign since nothing needs flushing.
      "$_ssh_add_bin" -D 2>/dev/null || true
    fi

    mkdir -p "$nucleus_config_dir"
    printf '%s\n' "$new_fingerprint" >"$managed_ssh_manifest"
    # Owner-read-only: a fingerprint correlates keys across systems.
    chmod 600 "$managed_ssh_manifest"
  fi
fi
