#!/usr/bin/env bash
# Reset service health: delete every health record at apply time.
# The owner is nucleus_svc.health_records.clear_all; the watchdog recreates
# records on demand, so wiping stale state is safe and avoids cross-boot residue.
set -euo pipefail

SCRIPT_DIR="$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd -P)"
# shellcheck source=../lib/bash-guard.sh
. "$SCRIPT_DIR/../lib/bash-guard.sh"
bash_guard_require 5 1 reset-service-health

# WHY python3 on PATH: activation runs inside a shell with the managed runtime,
# and the checkout's src/ is four levels up from this file.
exec python3 -c 'import sys; sys.path.insert(0, sys.argv[1]); from nucleus_svc.health_records import clear_all; clear_all()' "$SCRIPT_DIR/../../.."
