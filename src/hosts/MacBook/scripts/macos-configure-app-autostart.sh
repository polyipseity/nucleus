#!/usr/bin/env bash
# Converge GUI app auto-start to the apps.json registry on macOS.
#
# WHY: this replaces the ad-hoc per-app login-item scripts and the inline
# steam-autostart disable with one registry-driven mechanism we own. Each app
# declares its desired state in apps.json, its native auto-start is neutralized,
# and exactly one uniform mechanism remains.
#
# The owner is nucleus_integrations.autostart, which resolves the console user
# itself, so headless and SSH sessions degrade to a reported skip.
set -euo pipefail

SCRIPT_DIR="$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd -P)"
REPO_ROOT="$(CDPATH='' cd -- "$SCRIPT_DIR/../../../.." && pwd -P)"
# WHY python3 on PATH: activation runs inside a shell with the managed runtime.
exec python3 -c 'import sys; sys.path.insert(0, sys.argv[1]); from pathlib import Path; from nucleus_integrations.autostart import run; raise SystemExit(run(("apply",), root=Path(sys.argv[2])))' "$REPO_ROOT/src" "$REPO_ROOT"
