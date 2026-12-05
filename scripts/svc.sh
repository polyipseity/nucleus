#!/usr/bin/env bash
# Live-repo entry point for nucleus svc. Runs the checkout's own package so a
# git pull takes effect before the store-bundled nucleus-svc is rebuilt.
set -euo pipefail

SCRIPT_DIR=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
# shellcheck source=../src/scripts/lib/bash-guard.sh
. "$SCRIPT_DIR/../src/scripts/lib/bash-guard.sh"
bash_guard_require 5 1 svc

exec python3 -c 'import sys
sys.path.insert(0, sys.argv[1])
from nucleus import Invocation
from nucleus_svc import main
raise SystemExit(main(Invocation("svc", tuple(sys.argv[2:]), frozenset(), {})))' \
  "$SCRIPT_DIR/../src" "$@"
