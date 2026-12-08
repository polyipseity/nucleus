#!/usr/bin/env bash
# Cap battery charging at 80 % for the console user.
# The owner is nucleus_macos.charge_limit; this file only hands over to it, so
# the firmware gate and the console-user scoping have one implementation.
set -euo pipefail

SCRIPT_DIR="$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd -P)"
# WHY python3 on PATH: activation runs inside a shell with the managed runtime,
# and the checkout's src/ is four levels up from this file.
exec python3 -c 'import sys; sys.path.insert(0, sys.argv[1]); from nucleus_macos.charge_limit import run; raise SystemExit(run(tuple(sys.argv[2:])))' "$SCRIPT_DIR/../../.." "$@"
