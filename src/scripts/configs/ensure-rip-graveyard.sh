#!/usr/bin/env bash
# shellcheck shell=bash
# ensure-rip-graveyard.sh - create the rip graveyard under the nucleus USER root.
#
# rip reads RIP_GRAVEYARD from the environment (src/modules/lib/env-secrets.nix),
# which an activation, a cron job, or sudo does not necessarily carry. The
# directory is created here so the first deletion from such a process lands in
# the managed root instead of rip's per-session $TMPDIR default.
set -euo pipefail

SCRIPT_DIR="$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd -P)"
# shellcheck source=../lib/bash-guard.sh
. "$SCRIPT_DIR/../lib/bash-guard.sh"
bash_guard_require 5 1 ensure-rip-graveyard
# WHY: a caller that pinned NUCLEUS_OUTPUT_LABEL keeps it, and the lines below
# take this script's own name when nothing did.
if [ -z "${NUCLEUS_OUTPUT_LABEL:-}" ]; then
  NUCLEUS_OUTPUT_LABEL="$(nucleus-utils shell command-label "$0")" || exit 1
  export NUCLEUS_OUTPUT_LABEL
fi

_erg_graveyard="$(nucleus-utils shell user-root)/state/rip/graveyard"

if [ ! -d "$_erg_graveyard" ]; then
  mkdir -p "$_erg_graveyard"
  nucleus-utils output notice "created rip graveyard: $_erg_graveyard"
fi
