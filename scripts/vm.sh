#!/usr/bin/env bash
# Live-repo entry point for nucleus vm. Runs the checkout's own package so a
# git pull takes effect before the store-bundled nucleus-vm is rebuilt.
set -euo pipefail

SCRIPT_DIR=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
# shellcheck source=../src/scripts/lib/bash-guard.sh
. "$SCRIPT_DIR/../src/scripts/lib/bash-guard.sh"
bash_guard_require 5 1 vm

exec python3 -c 'import sys
sys.path.insert(0, sys.argv[1])
from nucleus import Invocation
from nucleus_vm import main
raise SystemExit(main(Invocation("vm", tuple(sys.argv[2:]), frozenset(), {})))' \
  "$SCRIPT_DIR/../src" "$@"
