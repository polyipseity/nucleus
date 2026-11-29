#!/usr/bin/env bash
# Focused tests for the qmd model copy entrypoint.
# No network and no Nix build: the "store" fixtures are small local files.
set -euo pipefail

SCRIPT_DIR="$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd -P)"
REPO_ROOT="$(CDPATH='' cd -- "$SCRIPT_DIR/../.." && pwd -P)"
# shellcheck source=./test-lib.sh
. "$SCRIPT_DIR/test-lib.sh"

require_command jq "the model manifest is JSON"

ENTRYPOINT="$REPO_ROOT/src/scripts/agents/provision-qmd-models.sh"
WORK="$(mktemp -d)"
trap 'rm -rf -- "$WORK"' EXIT
export NUCLEUS_REPO_ROOT="$REPO_ROOT"

MODEL_NAMES=(
  embeddinggemma-300M-Q8_0.gguf
  qmd-query-expansion-1.7B-q4_k_m.gguf
  qwen3-reranker-0.6b-q8_0.gguf
)

make_sources() {
  local _dir="$1" _name
  mkdir -p "$_dir"
  for _name in "${MODEL_NAMES[@]}"; do
    printf 'GGUF fixture %s\n' "$_name" >"$_dir/$_name"
  done
}

make_manifest() {
  local _dir="$1" _out="$2" _name
  : >"$_out"
  for _name in "${MODEL_NAMES[@]}"; do
    jq -n --arg file "$_name" --arg source "$_dir/$_name" '{file: $file, source: $source}' >>"$_out"
  done
  jq -s . "$_out" >"$_out.json"
  mv "$_out.json" "$_out"
}

if [ ! -f "$ENTRYPOINT" ]; then
  for _name in \
    'copies every pinned model into the target directory' \
    'rewrites a target whose hash no longer matches the store source' \
    'fails when a store source is missing' \
    'fails when a store source is empty' \
    'fails when the copied target is empty' \
    'is idempotent when nothing changed'; do
    assert_fail "$_name" "$ENTRYPOINT does not exist"
  done
  printf 'qmd model provisioning tests: %s failed, %s passed\n' "$TESTS_FAILED" "$TESTS_PASSED"
  exit 1
fi

STORE="$WORK/store"
TARGET="$WORK/models/qmd"
MANIFEST="$WORK/models.json"
make_sources "$STORE"
make_manifest "$STORE" "$MANIFEST"

OUT="$WORK/out"
ERR="$WORK/err"
if bash "$ENTRYPOINT" "$TARGET" "$(command -v sha256sum)" "$(command -v jq)" "$(cat "$MANIFEST")" >"$OUT" 2>"$ERR"; then
  assert_pass 'copies every pinned model into the target directory'
else
  assert_fail 'copies every pinned model into the target directory' "out=$(cat "$OUT") err=$(cat "$ERR")"
fi
for _name in "${MODEL_NAMES[@]}"; do
  if [ -s "$TARGET/$_name" ] && cmp -s "$STORE/$_name" "$TARGET/$_name"; then
    assert_pass "deployed $_name with matching bytes"
  else
    assert_fail "deployed $_name with matching bytes" 'target missing or different'
  fi
done

if bash "$ENTRYPOINT" "$TARGET" "$(command -v sha256sum)" "$(command -v jq)" "$(cat "$MANIFEST")" >"$OUT" 2>"$ERR" &&
  grep -q 'already current' "$OUT"; then
  assert_pass 'is idempotent when nothing changed'
else
  assert_fail 'is idempotent when nothing changed' "out=$(cat "$OUT") err=$(cat "$ERR")"
fi

printf 'tampered\n' >"$STORE/${MODEL_NAMES[0]}"
if bash "$ENTRYPOINT" "$TARGET" "$(command -v sha256sum)" "$(command -v jq)" "$(cat "$MANIFEST")" >"$OUT" 2>"$ERR" &&
  cmp -s "$STORE/${MODEL_NAMES[0]}" "$TARGET/${MODEL_NAMES[0]}"; then
  assert_pass 'rewrites a target whose hash no longer matches the store source'
else
  assert_fail 'rewrites a target whose hash no longer matches the store source' "out=$(cat "$OUT") err=$(cat "$ERR")"
fi

MISSING_MANIFEST="$WORK/missing.json"
jq -n --arg file "${MODEL_NAMES[0]}" --arg source "$WORK/absent.gguf" '[{file: $file, source: $source}]' >"$MISSING_MANIFEST"
if bash "$ENTRYPOINT" "$TARGET" "$(command -v sha256sum)" "$(command -v jq)" "$(cat "$MISSING_MANIFEST")" >"$OUT" 2>"$ERR"; then
  assert_fail 'fails when a store source is missing' 'the copy returned zero'
elif grep -q 'model source missing' "$ERR"; then
  assert_pass 'fails when a store source is missing'
else
  assert_fail 'fails when a store source is missing' "err=$(cat "$ERR")"
fi

EMPTY_SOURCE="$WORK/empty.gguf"
: >"$EMPTY_SOURCE"
EMPTY_MANIFEST="$WORK/empty-source.json"
jq -n --arg file "${MODEL_NAMES[0]}" --arg source "$EMPTY_SOURCE" '[{file: $file, source: $source}]' >"$EMPTY_MANIFEST"
if bash "$ENTRYPOINT" "$TARGET" "$(command -v sha256sum)" "$(command -v jq)" "$(cat "$EMPTY_MANIFEST")" >"$OUT" 2>"$ERR"; then
  assert_fail 'fails when a store source is empty' 'the copy returned zero'
elif grep -q 'model source empty' "$ERR"; then
  assert_pass 'fails when a store source is empty'
else
  assert_fail 'fails when a store source is empty' "err=$(cat "$ERR")"
fi

# A stub install removes the bytes after the copy, proving the post-copy assert
# is what catches an empty target rather than the source-side check alone.
STUBS="$WORK/stubs"
mkdir -p "$STUBS"
cat >"$STUBS/install" <<'STUB'
#!/usr/bin/env bash
set -euo pipefail
target="${@: -1}"
: >"$target"
STUB
chmod +x "$STUBS/install"
printf 'GGUF fixture\n' >"$EMPTY_SOURCE"
if PATH="$STUBS:$PATH" bash "$ENTRYPOINT" "$TARGET" "$(command -v sha256sum)" "$(command -v jq)" "$(cat "$EMPTY_MANIFEST")" >"$OUT" 2>"$ERR"; then
  assert_fail 'fails when the copied target is empty' 'the copy returned zero'
elif grep -q 'deployed model empty' "$ERR"; then
  assert_pass 'fails when the copied target is empty'
else
  assert_fail 'fails when the copied target is empty' "err=$(cat "$ERR")"
fi

printf 'qmd model provisioning tests: %s failed, %s passed\n' "$TESTS_FAILED" "$TESTS_PASSED"
[ "$TESTS_FAILED" -eq 0 ]
