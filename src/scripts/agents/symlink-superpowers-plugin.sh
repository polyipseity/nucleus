#!/usr/bin/env bash
# Idempotently symlinks the superpowers plugin into <nucleusUserRoot>/plugins/.
# Uses the shell verb for the platform-specific path.
set -euo pipefail

SCRIPT_DIR="$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd -P)"
# shellcheck source=../lib/bash-guard.sh
. "$SCRIPT_DIR/../lib/bash-guard.sh"
bash_guard_require 5 1 symlink-superpowers-plugin

_ssp_src="$1"
_ssp_target="$(nucleus-utils shell user-root)/plugins/superpowers"

if [ -L "$_ssp_target" ] && [ "$(readlink "$_ssp_target")" = "$_ssp_src" ]; then
  nucleus-utils output say --label superpowers "superpowers symlink already converged; skipping"
else
  mkdir -p "$(dirname "$_ssp_target")"
  ln -sfn "$_ssp_src" "$_ssp_target"
  nucleus-utils output say --label superpowers "superpowers symlinked to $_ssp_src"
fi
