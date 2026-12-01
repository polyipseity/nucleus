#!/usr/bin/env bash
# Checks the shape of the pi extension surface without a type checker.
#
# WHY shape, not types: type-aware checking needs pi's whole runtime dependency
# closure. Mapping only its published declarations leaves 40 or more errors from
# inside pi itself, and vendoring the closure costs more coupling than the
# findings it would catch. The bun suites under tests/users/default/pi/extensions/
# are the gate for the behaviour these files provide.

set -euo pipefail

SCRIPT_DIR="$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd -P)"
# shellcheck source=./test-lib.sh
. "$SCRIPT_DIR/test-lib.sh"

EXT_DIR="$SCRIPT_DIR/../../src/users/default/pi/extensions"
readonly EXT_DIR

section 1 "every extension file exports a default factory"

_checked=0
while IFS= read -r _file; do
  _checked=$((_checked + 1))
  if grep -qE 'export default ' "$_file"; then
    assert_pass "$(basename "$_file") exports a default factory"
  else
    assert_fail "$(basename "$_file") exports a default factory" "no 'export default' in $_file"
  fi
done < <(find "$EXT_DIR" -maxdepth 1 -name '*.ts' -type f | LC_ALL=C sort)

if [ "$_checked" -eq 0 ]; then
  assert_fail "extension files were discovered" "no .ts files under $EXT_DIR"
fi

section 2 "no findings baseline remains"

if [ -e "$SCRIPT_DIR/../fixtures/typescript-findings.baseline" ]; then
  assert_fail "the TypeScript findings baseline is gone" "tests/fixtures/typescript-findings.baseline still exists"
else
  assert_pass "the TypeScript findings baseline is gone"
fi

section 3 "the test runtime no longer declares deno"

if grep -qF 'require_command deno' "$SCRIPT_DIR/../../src/scripts/tests/test-lib.sh"; then
  assert_fail "test-lib no longer requires deno" "require_command deno is still present"
else
  assert_pass "test-lib no longer requires deno"
fi

section 4 "the guidance records the real constraint"

_guidance="$SCRIPT_DIR/../../src/users/default/agents/instructions/typing-conventions.instructions.md"
if grep -qF 'runtime dependency closure' "$_guidance"; then
  assert_pass "typing-conventions records the dependency-closure constraint"
else
  assert_fail "typing-conventions records the dependency-closure constraint" "the baseline paragraph is still there"
fi

finish_tests
