#!/usr/bin/env bash
# WHY: the ai command is one Python module, so the manifest it declares is the
# only copy of that path. The divergence the old twin comparison caught was
# exactly a second entry point that named its own manifest.
#
# The real command is also run against a read-only action, so a module that stops
# answering fails here rather than silently owning a second implementation again.
# shellcheck source=./test-lib.sh
. "$(CDPATH='' cd -- "$(dirname "${BASH_SOURCE[0]}")" && pwd)/test-lib.sh"

REPO_ROOT="$(CDPATH='' cd -- "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
AI_PY="$REPO_ROOT/src/nucleus_ai/context.py"

require_command git "the tracked-file assertion runs git ls-files"

# The paths the module declares, forward slashes as written, one per line.
_ai_py_manifests() {
  sed -n 's/^MODELS_MANIFEST = "\([^"]*\)".*$/\1/p' "$AI_PY"
}

test_module_manifest_paths_resolve() {
  local _path
  local _declared
  _declared="$(_ai_py_manifests)"
  if [ -z "$_declared" ]; then
    assert_fail "nucleus_ai declares a manifest path" 'no MODELS_MANIFEST = "..." assignment'
    return
  fi
  while IFS= read -r _path; do
    [ -n "$_path" ] || continue
    if [ -f "$REPO_ROOT/$_path" ]; then
      assert_pass "nucleus_ai manifest path resolves ($_path)"
    else
      assert_fail "nucleus_ai manifest path resolves" "no such file: $_path"
    fi
  done <<<"$_declared"
}

test_module_manifest_paths_are_tracked() {
  local _path
  local _declared
  _declared="$(_ai_py_manifests)"
  if [ -z "$_declared" ]; then
    assert_fail "ai manifest paths are tracked files" 'no manifest path extracted from the module'
    return
  fi
  while IFS= read -r _path; do
    [ -n "$_path" ] || continue
    if git -C "$REPO_ROOT" ls-files --error-unmatch -- "$_path" >/dev/null 2>&1; then
      assert_pass "ai manifest path is tracked ($_path)"
    else
      assert_fail "ai manifest path is tracked" "untracked: $_path"
    fi
  done <<<"$_declared"
}

test_command_answers() {
  local _out
  _out="$(nucleus_command ai list --json 2>&1)"
  if printf '%s' "$_out" | grep -q '"profiles"'; then
    assert_pass "nucleus ai list --json answers through the nucleus_ai module"
  else
    assert_fail "nucleus ai list --json answers through the nucleus_ai module" "output: $_out"
  fi
}

test_module_manifest_paths_resolve
test_module_manifest_paths_are_tracked
test_command_answers
finish_tests
