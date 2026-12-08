#!/usr/bin/env bash
# Converge per-app menu-bar and tray icon visibility to the apps.json registry.
#
# WHY set the app-native preference instead of disabling it: icon visibility is
# an AND, so the icon shows only when the app-native setting and the OS both
# allow it. Inverted keys (BetterDisplay hideMenuIcon, Rectangle
# hideMenubarIcon, LuLu noIconMode) come through iconVisibleValue /
# iconHiddenValue, never a disable flag.
#
# The owner is nucleus_integrations.menu_bar, which resolves the console user
# itself, so headless and SSH sessions degrade to a reported skip.
set -euo pipefail

SCRIPT_DIR="$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd -P)"
REPO_ROOT="$(CDPATH='' cd -- "$SCRIPT_DIR/../../../.." && pwd -P)"
# WHY python3 on PATH: activation runs inside a shell with the managed runtime.
exec python3 -c 'import sys; sys.path.insert(0, sys.argv[1]); from nucleus_integrations.menu_bar import main; raise SystemExit(main(("apply",)))' "$REPO_ROOT/src"
