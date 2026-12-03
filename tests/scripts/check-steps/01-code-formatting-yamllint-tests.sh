#!/usr/bin/env bash
# shellcheck shell=bash
# Run the Windows yamllint regression test for step 01 on hosts with pwsh.
# CI on windows-latest is authoritative for Windows behavior; this POSIX runner
# keeps the regression wired into the shell test suite where pwsh is present.

set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../../.." && pwd)"
TEST="$REPO_ROOT/tests/scripts/check-steps/01-code-formatting-yamllint-tests.ps1"

if ! command -v pwsh >/dev/null 2>&1; then
  echo "SKIP 01-code-formatting-yamllint-tests.ps1 (pwsh not available)"
  exit 0
fi

pwsh -NoProfile -File "$TEST"
