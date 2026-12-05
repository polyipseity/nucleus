#!/usr/bin/env bash
# Live-repo entry point for nucleus logs. Runs the checkout's own package so a
# git pull takes effect before the store-bundled nucleus-logs is rebuilt.
set -euo pipefail

SCRIPT_DIR=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
# shellcheck source=../src/scripts/lib/bash-guard.sh
. "$SCRIPT_DIR/../src/scripts/lib/bash-guard.sh"
bash_guard_require 5 1 logs

exec python3 -c 'import sys
sys.path.insert(0, sys.argv[1])
from nucleus import Invocation
from nucleus_logs import main
raise SystemExit(main(Invocation("logs", tuple(sys.argv[2:]), frozenset(), {})))' \
  "$SCRIPT_DIR/../src" "$@"
