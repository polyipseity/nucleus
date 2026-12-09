#!/usr/bin/env bash
# Clear service enable gates for managed live instances without starting them.
# $1: service registry document. $2: host name. $3+: the svc command, which
# receives one `enable <target>` call per live instance.
set -euo pipefail

SCRIPT_DIR="$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd -P)"
# shellcheck source=../lib/bash-guard.sh
. "$SCRIPT_DIR/../lib/bash-guard.sh"
# shellcheck source=../lib/service-targets.sh
. "$SCRIPT_DIR/../lib/service-targets.sh"

bash_guard_require 5 1 managed-services-enable

_registry="$1"
_host="$2"
shift 2

_targets="$(service_targets_for_host "$_registry" "$_host")"
while IFS= read -r _target; do
  [ -n "$_target" ] || continue
  "$@" enable "$_target"
done <<<"$_targets"
