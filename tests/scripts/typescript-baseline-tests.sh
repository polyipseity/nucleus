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

finish_tests
