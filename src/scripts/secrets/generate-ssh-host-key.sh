#!/usr/bin/env bash
# Verify /etc/ssh/ssh_host_ed25519_key exists so that the apply pre-flight
# can derive the machine age public key from it.
# On freshly provisioned machines the OS may not have generated host keys
# yet; ssh-keygen -A creates all standard host key types.

set -euo pipefail

SCRIPT_DIR="$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)"
# shellcheck source=../lib/bash-guard.sh
. "$SCRIPT_DIR/../lib/bash-guard.sh"
bash_guard_require 5 1 generate-ssh-host-key

# WHY: a caller that pinned NUCLEUS_OUTPUT_LABEL keeps it, and the lines below
# take this script's own name when nothing did.
if [ -z "${NUCLEUS_OUTPUT_LABEL:-}" ]; then
  NUCLEUS_OUTPUT_LABEL="$(nucleus-utils shell command-label "$0")" || exit 1
  export NUCLEUS_OUTPUT_LABEL
fi

usage() {
  nucleus-utils shell print-usage "$(basename "$0")" "" \
    "Generate SSH host keys if missing. No arguments accepted."
  cat <<'EOF'
  -h, --help  Show this help message and exit
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
  -h | --help)
    usage
    exit 0
    ;;
  *)
    nucleus-utils output error "unknown argument: $1"
    exit 1
    ;;
  esac
done

_gsk_host_key="/etc/ssh/ssh_host_ed25519_key"

if [ -f "$_gsk_host_key" ]; then
  exit 0
fi

nucleus-utils output say --label SSH "$_gsk_host_key not found; generating SSH host keys..."
# Pass PATH explicitly so sudo finds the Nix openssh ssh-keygen.
if ! sudo env "PATH=$PATH" ssh-keygen -A; then
  nucleus-utils output die --label SSH "ssh-keygen -A failed; cannot generate SSH host keys." || exit 1
fi

if [ ! -f "$_gsk_host_key" ]; then
  nucleus-utils output die --label SSH "ssh-keygen -A completed but $_gsk_host_key is still absent." || exit 1
fi

nucleus-utils output say --label SSH "SSH host keys generated successfully."
