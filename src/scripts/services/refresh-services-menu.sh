#!/usr/bin/env bash
# Refresh LaunchServices and pasteboard caches so the Services menu matches the
# store without a logout.
# The owner is nucleus_macos.services_menu; this file only hands over to it, so
# the cache order and the console-user rescan have one implementation.
set -euo pipefail

SCRIPT_DIR="$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd -P)"
# WHY python3 on PATH: activation runs inside a shell with the managed runtime,
# and the checkout's src/ is two levels up from this file.
exec python3 -c 'import sys; sys.path.insert(0, sys.argv[1]); from nucleus_macos.services_menu import run; raise SystemExit(run(tuple(sys.argv[2:])))' "$SCRIPT_DIR/../.." "$@"
