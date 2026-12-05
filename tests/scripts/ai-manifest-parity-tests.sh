#!/usr/bin/env bash
# WHY: the ai command is one Python module now, and both entry points hand over
# to it, so the drift this suite guards has moved. The module's declared model
# manifest must still resolve and be tracked, and scripts/ai.ps1 must carry no
# second copy of that path: the divergence the old twin comparison caught was
# exactly a Windows script that named its own manifest.
#
# Both entry points are also run against the same read-only action, so a shim
# that stops reaching the module fails here rather than silently owning a
# second implementation again.
# shellcheck source=./test-lib.sh
. "$(CDPATH='' cd -- "$(dirname "${BASH_SOURCE[0]}")" && pwd)/test-lib.sh"

REPO_ROOT="$(CDPATH='' cd -- "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
AI_PY="$REPO_ROOT/src/nucleus_ai/context.py"
AI_PS1="$REPO_ROOT/scripts/ai.ps1"

require_command git "the tracked-file assertion runs git ls-files"
require_command pwsh "the handover assertion runs the Windows entry point"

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

test_ps1_shim_carries_no_manifest() {
  local _found
  # shellcheck disable=SC2016 # reason: $ModelsJson is the literal text matched in the PowerShell source, not a shell expansion
  _found="$(sed -n '/^[[:space:]]*\$ModelsJson[[:space:]]*=[[:space:]]*Join-Path/p' "$AI_PS1")"
  if [ -z "$_found" ]; then
    assert_pass "ai.ps1 declares no manifest path of its own"
  else
    assert_fail "ai.ps1 declares no manifest path of its own" 'the shim carries a ModelsJson assignment; delete it and let the module resolve the manifest'
  fi
}

test_ps1_shim_hands_over() {
  local _text
  _text="$(tr -d '\r' <"$AI_PS1")"
  if grep -qF 'Invoke-NucleusPythonHandover' <<<"$_text" &&
    grep -qF -- '-Module' <<<"$_text" &&
    grep -qF "'nucleus_ai'" <<<"$_text"; then
    assert_pass "ai.ps1 hands over to the nucleus_ai module"
  else
    assert_fail "ai.ps1 hands over to the nucleus_ai module" 'no Invoke-NucleusPythonHandover -Module nucleus_ai call'
  fi
}

test_entry_points_answer_identically() {
  local _ps1 _sh
  _sh="$(bash "$REPO_ROOT/scripts/ai.sh" list --json 2>&1)"
  _ps1="$(pwsh -NoLogo -NoProfile -NonInteractive -File "$AI_PS1" list --json 2>&1)"
  if [ -n "$_sh" ] && [ "$_sh" = "$_ps1" ]; then
    assert_pass "ai.sh and ai.ps1 print the same list --json output"
  else
    assert_fail "ai.sh and ai.ps1 print the same list --json output" "sh=[$_sh] ps1=[$_ps1]"
  fi
}

test_module_manifest_paths_resolve
test_module_manifest_paths_are_tracked
test_ps1_shim_carries_no_manifest
test_ps1_shim_hands_over
test_entry_points_answer_identically
finish_tests
