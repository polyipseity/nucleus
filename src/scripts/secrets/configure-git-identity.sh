#!/usr/bin/env bash
# Reads identity from SOPS decrypted secret and writes to ~/.config/git/identity.

set -euo pipefail

SCRIPT_DIR="$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd -P)"
# shellcheck source=../lib/bash-guard.sh
. "$SCRIPT_DIR/../lib/bash-guard.sh"
bash_guard_require 5 1 configure-git-identity
# shellcheck source=../lib/lib.sh
. "$SCRIPT_DIR/../lib/lib.sh"

_git_secret_path="$1"
_git_bin="$2"

if [ ! -f "$_git_secret_path" ]; then
  nucleus-utils output die --label git-identity "missing decrypted Git identity secret at $_git_secret_path." || exit 1
fi

identity_name="$(/usr/bin/grep -m1 '^name=' "$_git_secret_path" | /usr/bin/cut -d '=' -f 2-)"
identity_email="$(/usr/bin/grep -m1 '^email=' "$_git_secret_path" | /usr/bin/cut -d '=' -f 2-)"
identity_signing_key="$(/usr/bin/grep -m1 '^signingKey=' "$_git_secret_path" | /usr/bin/cut -d '=' -f 2-)"

if [ -z "$identity_name" ] || [ -z "$identity_email" ] || [ -z "$identity_signing_key" ]; then
  nucleus-utils output die --label git-identity "git identity payload must include name/email/signingKey entries." || exit 1
fi

# Write to the dedicated identity include file, not to the HM-managed config.
identity_file="$HOME/.config/git/identity"
mkdir -p "$(dirname "$identity_file")"
"$_git_bin" config --file "$identity_file" user.name "$identity_name"
"$_git_bin" config --file "$identity_file" user.email "$identity_email"
"$_git_bin" config --file "$identity_file" user.signingkey "$identity_signing_key"
# Restrict the identity include file to owner-read-only: it contains the
# GPG signing key reference, which minimises visibility to other local users.
chmod 600 "$identity_file"
