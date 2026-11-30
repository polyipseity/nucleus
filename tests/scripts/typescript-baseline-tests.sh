#!/usr/bin/env bash
# D4: the recorded TypeScript findings baseline is exact and enforced.
# Deno findings already in the baseline are tracked; a new one fails the suite.

set -euo pipefail

SCRIPT_DIR="$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd -P)"
REPO_ROOT="$(CDPATH='' cd -- "$SCRIPT_DIR/../.." && pwd -P)"
readonly SCRIPT_DIR REPO_ROOT
# shellcheck source=./test-lib.sh
. "$SCRIPT_DIR/test-lib.sh"

require_command deno "the TypeScript baseline is produced by deno check"
require_command python3 "the baseline normalizer is Python"

BASELINE="$REPO_ROOT/tests/fixtures/typescript-findings.baseline"
readonly BASELINE
_tmp="$(mktemp -d)"
trap 'rm -rf "$_tmp"' EXIT

section 1 "findings baseline is recorded and non-empty"

if [ -s "$BASELINE" ]; then
  assert_pass "baseline file is present and non-empty"
else
  assert_fail "baseline file is present and non-empty" "missing or empty $BASELINE"
  finish_tests
fi

section 2 "current deno check findings match the recorded baseline"

mapfile -t _ts_files < <(cd "$REPO_ROOT" && find src tests -name '*.ts' -type f -print | LC_ALL=C sort)
if [ "${#_ts_files[@]}" -eq 0 ]; then
  assert_fail "TypeScript sources were discovered" "no .ts files under src or tests"
  finish_tests
fi
assert_pass "TypeScript sources were discovered"

set +e
(cd "$REPO_ROOT" && NO_COLOR=1 deno check --no-config "${_ts_files[@]}") >"$_tmp/check.log" 2>&1
set -e

python3 - "$_tmp/check.log" "$REPO_ROOT" >"$_tmp/actual" <<'PY'
import os
import re
import sys

text = open(sys.argv[1], errors='replace').read()
root = os.path.realpath(sys.argv[2]) + '/'
lines = text.splitlines()
items = []
for i, line in enumerate(lines):
    match = re.match(r'TS(\d+) \[ERROR\]:', line)
    if not match:
        continue
    for following in lines[i + 1:i + 12]:
        loc = re.search(r'at file://([^:]+):(\d+):(\d+)', following)
        if loc:
            path = loc.group(1)
            if path.startswith(root):
                path = path[len(root):]
            items.append(f'{path}:{loc.group(2)}:{loc.group(3)} TS{match.group(1)}')
            break
print('\n'.join(sorted(set(items))))
PY

if diff -u "$BASELINE" "$_tmp/actual" >"$_tmp/diff"; then
  assert_pass "no new TypeScript findings beyond the recorded baseline"
else
  assert_fail "no new TypeScript findings beyond the recorded baseline" "$(head -20 "$_tmp/diff")"
fi

section 3 "the test runtime declares deno"

require_command nix-instantiate "the runtime declaration check uses focused Nix eval"

# The app wrapper is a derivation, so eval its buildCommand rather than text:
# makeBinPath embeds each runtimeInput as a store path on the exported PATH.
# shellcheck disable=SC2016 # reason: ${system} is Nix interpolation, not shell expansion
_runtime_expr='let
  flakeInputs = (builtins.getFlake (builtins.toPath "'"$REPO_ROOT"'/src")).inputs;
  outputs = (import (builtins.toPath ("'"$REPO_ROOT"'/src/flake.nix"))).outputs flakeInputs;
  systems = [ "aarch64-darwin" "x86_64-linux" ];
  declaresDeno = system: builtins.match ".*deno-[0-9][^/]*/bin.*" outputs.packages.${system}.nucleus-test.buildCommand != null;
in if builtins.all declaresDeno systems then "yes" else "no"'
if _runtime_result="$(nix-instantiate --eval --raw --strict --expr "$_runtime_expr" 2>"$_tmp/nix-eval.err")" &&
  [ "$_runtime_result" = "yes" ]; then
  assert_pass "nucleus-test runtimeInputs include deno on both systems"
else
  assert_fail "nucleus-test runtimeInputs include deno on both systems" "eval=$_runtime_result $(cat "$_tmp/nix-eval.err")"
fi

# WHY: preflight_check is the central gate in src/scripts/tests/test-lib.sh, so
# a probe that records require_command calls fails if deno is dropped there.
_preflight_probe="$_tmp/preflight-probe.sh"
cat >"$_preflight_probe" <<'PROBE'
set -euo pipefail
. "$1/src/scripts/tests/test-lib.sh"
require_command() { printf '%s\n' "$1"; }
python3() { return 0; }
preflight_check
PROBE
if _calls="$(NUCLEUS_REPO_ROOT="$REPO_ROOT" bash "$_preflight_probe" "$REPO_ROOT" 2>"$_tmp/preflight.err")"; then
  if printf '%s\n' "$_calls" | grep -qx deno; then
    assert_pass "test preflight requires deno"
  else
    assert_fail "test preflight requires deno" "preflight calls: $_calls"
  fi
else
  assert_fail "test preflight requires deno" "probe failed: $(cat "$_tmp/preflight.err")"
fi

section 4 "baseline guidance covers source edits"

_guidance="$REPO_ROOT/src/users/default/agents/instructions/typing-conventions.instructions.md"
if grep -qF 'Regenerate the baseline after source edits' "$_guidance" &&
  grep -qF 'a line shift' "$_guidance" &&
  grep -qF 'a deleted source file' "$_guidance"; then
  assert_pass "typing-conventions covers line shifts and deletions"
else
  assert_fail "typing-conventions covers line shifts and deletions" "missing regeneration guidance"
fi

finish_tests
