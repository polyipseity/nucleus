#!/usr/bin/env bash
# Hermes skill links come from the registry, not from a tracked symlink tree.

set -Eeuo pipefail

SCRIPT_DIR="$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd -P)"
# shellcheck source=./test-lib.sh
. "$SCRIPT_DIR/test-lib.sh"
ensure_safe_rm_env

REPO_ROOT="$(CDPATH='' cd -- "$SCRIPT_DIR/../.." && pwd -P)"
readonly REPO_ROOT

require_command uv "registry layout checks are Python-based"
require_command jq "the linking probe reads the registry with jq"
require_command check-jsonschema "the registry probe needs schema validation"

REGISTRY="$REPO_ROOT/src/modules/configs/hermes-skills.json"
SCHEMA="$REPO_ROOT/src/modules/configs/hermes-skills.schema.json"
MODULE="$REPO_ROOT/src/modules/hermes-agent.nix"
readonly REGISTRY SCHEMA MODULE

section 1 "Registry and project-scope bundles"

if check-jsonschema --schemafile "$SCHEMA" "$REGISTRY" >/dev/null 2>&1; then
  assert_pass "shipped registry matches its schema"
else
  assert_fail "shipped registry matches its schema" "check-jsonschema rejected $REGISTRY"
fi

if [ -d "$REPO_ROOT/src/users/default/hermes/skills" ] || [ -L "$REPO_ROOT/src/users/default/hermes/skills" ]; then
  assert_fail "tracked Hermes skills symlink tree is gone" "src/users/default/hermes/skills still exists"
else
  assert_pass "tracked Hermes skills symlink tree is gone"
fi

for name in nucleus-citation nucleus-harness nucleus-platform nucleus-policy nucleus-service nucleus-vm; do
  if test -f "$REPO_ROOT/.agents/skills/$name/SKILL.md"; then
    assert_pass "project skill exists: $name"
  else
    assert_fail "project skill exists: $name" "missing .agents/skills/$name/SKILL.md"
  fi
done

if jq -e '.links | length == 6' "$REGISTRY" >/dev/null 2>&1; then
  assert_pass "registry lists exactly six nucleus links"
else
  assert_fail "registry lists exactly six nucleus links" "unexpected link count"
fi

section 2 "Activation wiring"

if grep -Fq 'options.hermesSkills.allowBuiltinSkills = lib.mkOption {' "$MODULE"; then
  assert_pass "module declares allowBuiltinSkills"
else
  assert_fail "module declares allowBuiltinSkills" "no option declaration in $MODULE"
fi

if grep -Fq 'src/modules/configs/hermes-skills.json' "$MODULE"; then
  assert_pass "activation pins the skill registry"
else
  assert_fail "activation pins the skill registry" "no registry path in $MODULE"
fi

# shellcheck disable=SC2016 # reason: the pattern is a literal Nix source token
if grep -Fq '${name}-reference' "$MODULE"; then
  assert_fail "transitional CLI link names are gone" "found \${name}-reference in $MODULE"
else
  assert_pass "transitional CLI link names are gone"
fi

if grep -Fq 'overlay.selectFirstLevelEntry "hermes" "skills"' "$MODULE"; then
  assert_fail "the whole overlay skills directory is no longer linked" "selectFirstLevelEntry still present"
else
  assert_pass "the whole overlay skills directory is no longer linked"
fi

for marker in hermes-skills-shell-begin hermes-skills-shell-end; do
  if grep -Fq "# $marker" "$MODULE"; then
    assert_pass "linking script has a $marker marker"
  else
    assert_fail "linking script has a $marker marker" "missing marker in $MODULE"
  fi
done

section 3 "Registry linking and blacklists"

TMP_ROOT="$(mktemp -d)"
readonly TMP_ROOT
trap 'rm -rf "$TMP_ROOT"' EXIT

FIXTURE_REPO="$TMP_ROOT/repo"
SKILLS_SH="$TMP_ROOT/hermes-skills.sh"
STUB_SEED="$TMP_ROOT/stub-seed.sh"
STUB_RIP="$TMP_ROOT/stub-rip.sh"
RIP_GRAVEYARD_TEST="$TMP_ROOT/graveyard"
mkdir -p "$FIXTURE_REPO" "$RIP_GRAVEYARD_TEST"
export FIXTURE_REPO RIP_GRAVEYARD_TEST

for name in nucleus-policy nucleus-vm; do
  mkdir -p "$FIXTURE_REPO/.agents/skills/$name"
  printf '%s\n' "name: $name" >"$FIXTURE_REPO/.agents/skills/$name/SKILL.md"
done

if project_python - "$MODULE" "$SKILLS_SH" 2>&1 <<'PY'
import sys
from pathlib import Path

text = Path(sys.argv[1]).read_text(encoding="utf-8")
start_marker = "# hermes-skills-shell-begin"
end_marker = "# hermes-skills-shell-end"
if start_marker not in text or end_marker not in text:
    raise SystemExit("module does not carry the linking script markers")
start = text.index(start_marker)
end = text.index(end_marker, start) + len(end_marker)
body = text[start:end]
lines = [line[4:] if line.startswith("    ") else line for line in body.splitlines()]
Path(sys.argv[2]).write_text("\n".join(lines) + "\n", encoding="utf-8")
PY
then
  assert_pass "linking script extracts from the module"
else
  assert_fail "linking script extracts from the module" "extraction failed"
fi

cat >"$STUB_SEED" <<'SH'
#!/bin/sh
set -eu
# The linking loop must pass the shared verb, not a linker of its own.
if [ "$1" != symlinks ] || [ "$2" != seed-writable ]; then
  printf '%s\n' "hermes-agent: unexpected seed verbs: $1 $2" >&2
  exit 1
fi
shift 2
target=$1
source=$2
mkdir -p "$(dirname "$target")"
ln -sfn "$FIXTURE_REPO/$source" "$target"
SH
cat >"$STUB_RIP" <<'SH'
#!/bin/sh
set -eu
while [ "$1" != '--' ]; do
  shift
done
shift
target=$1
base=$(basename "$target")
mv "$target" "$RIP_GRAVEYARD_TEST/$base-$(date +%s%N)"
SH
chmod 700 "$STUB_SEED" "$STUB_RIP"

CLI="$TMP_ROOT/home/.hermes/skills"
GATEWAY="$TMP_ROOT/home/.hermes/profiles/gateway/skills"
mkdir -p "$TMP_ROOT/home/.hermes/profiles/gateway"

write_registry() {
  jq -n \
    --argjson names "$1" \
    --argjson categories "$2" \
    '{
      "$schema": "./hermes-skills.schema.json",
      "blacklist": {"categories": $categories, "names": $names},
      "links": [
        {"name": "nucleus-policy", "source": ".agents/skills/nucleus-policy"},
        {"name": "nucleus-vm", "source": ".agents/skills/nucleus-vm"}
      ]
    }' >"$TMP_ROOT/registry.json"
}

run_linking() {
  sh "$SKILLS_SH" "$TMP_ROOT/registry.json" "${2:-$CLI}" "${3:-$GATEWAY}" "$1" \
    "$STUB_SEED" "$STUB_RIP" "$(command -v jq)" "MacBook"
}

write_registry '["nucleus-vm"]' '[]'
if run_linking true; then
  assert_pass "registry linking runs with builtins allowed"
else
  assert_fail "registry linking runs with builtins allowed" "linking script failed"
fi

if [ "$(readlink "$CLI/nucleus-policy" 2>/dev/null)" = "$FIXTURE_REPO/.agents/skills/nucleus-policy" ]; then
  assert_pass "CLI link uses the registry source and name"
else
  assert_fail "CLI link uses the registry source and name" "got '$(readlink "$CLI/nucleus-policy" 2>/dev/null)'"
fi

if [ "$(readlink "$GATEWAY/nucleus-policy" 2>/dev/null)" = "$FIXTURE_REPO/.agents/skills/nucleus-policy" ]; then
  assert_pass "gateway link follows the CLI registry name"
else
  assert_fail "gateway link follows the CLI registry name" "got '$(readlink "$GATEWAY/nucleus-policy" 2>/dev/null)'"
fi

if [ ! -e "$CLI/nucleus-vm" ] && [ ! -L "$CLI/nucleus-vm" ] &&
  grep -Fxq 'nucleus-vm' "$CLI/.curator_suppressed" &&
  grep -Fxq 'nucleus-vm' "$GATEWAY/.curator_suppressed"; then
  assert_pass "a blacklisted name is unlinked and suppressed in both profiles"
else
  assert_fail "a blacklisted name is unlinked and suppressed in both profiles" "name blacklist was not applied"
fi

if [ -e "$CLI/.no-bundled-skills" ] || [ -e "$GATEWAY/.no-bundled-skills" ]; then
  assert_fail "no opt-out marker when builtins are allowed" "marker written with allow=true"
else
  assert_pass "no opt-out marker when builtins are allowed"
fi

write_registry '["seed-by-name"]' '["risky"]'
for skills_dir in "$CLI" "$GATEWAY"; do
  mkdir -p "$skills_dir/seed-by-name" "$skills_dir/risky/seed-by-category" "$skills_dir/keep-me"
  printf '%s\n' 'name: seed-by-name' >"$skills_dir/seed-by-name/SKILL.md"
  printf '%s\n' 'name: seed-by-category' >"$skills_dir/risky/seed-by-category/SKILL.md"
  printf '%s\n' 'name: keep-me' >"$skills_dir/keep-me/SKILL.md"
done

if run_linking true; then
  assert_pass "registry linking applies both blacklist kinds"
else
  assert_fail "registry linking applies both blacklist kinds" "linking script failed"
fi

for skills_dir in "$CLI" "$GATEWAY"; do
  label="$(basename "$(dirname "$skills_dir")")"
  if [ ! -e "$skills_dir/seed-by-name" ] && [ ! -e "$skills_dir/risky/seed-by-category" ]; then
    assert_pass "$label: name and category matches are removed"
  else
    assert_fail "$label: name and category matches are removed" "seeded copies survived"
  fi
  if [ -f "$skills_dir/keep-me/SKILL.md" ]; then
    assert_pass "$label: an unmatched seeded skill remains"
  else
    assert_fail "$label: an unmatched seeded skill remains" "unmatched skill was removed"
  fi
  if grep -Fxq 'seed-by-name' "$skills_dir/.curator_suppressed" &&
    grep -Fxq 'seed-by-category' "$skills_dir/.curator_suppressed"; then
    assert_pass "$label: both removals are recorded"
  else
    assert_fail "$label: both removals are recorded" "suppression file is missing an entry"
  fi
done

if run_linking false; then
  assert_pass "registry linking runs with builtins disabled"
else
  assert_fail "registry linking runs with builtins disabled" "linking script failed"
fi

if [ -f "$TMP_ROOT/home/.hermes/.no-bundled-skills" ] &&
  [ -f "$TMP_ROOT/home/.hermes/profiles/gateway/.no-bundled-skills" ]; then
  assert_pass "the opt-out marker is written to both profiles"
else
  assert_fail "the opt-out marker is written to both profiles" "marker missing"
fi

if run_linking true; then
  assert_pass "registry linking runs when builtins are re-enabled"
else
  assert_fail "registry linking runs when builtins are re-enabled" "linking script failed"
fi

if [ ! -e "$TMP_ROOT/home/.hermes/.no-bundled-skills" ] &&
  [ ! -e "$TMP_ROOT/home/.hermes/profiles/gateway/.no-bundled-skills" ]; then
  assert_pass "a stale opt-out marker is removed on re-enable"
else
  assert_fail "a stale opt-out marker is removed on re-enable" "marker survived allow=true"
fi

section 4 "Late blacklist changes and case sensitivity"

AFTER_CLI="$TMP_ROOT/after-home/.hermes/skills"
AFTER_GATEWAY="$TMP_ROOT/after-home/.hermes/profiles/gateway/skills"
mkdir -p "$(dirname "$AFTER_CLI")" "$(dirname "$AFTER_GATEWAY")"

write_registry '[]' '[]'
if run_linking true "$AFTER_CLI" "$AFTER_GATEWAY"; then
  assert_pass "registry links deploy before a blacklist change"
else
  assert_fail "registry links deploy before a blacklist change" "linking script failed"
fi

if [ -L "$AFTER_CLI/nucleus-vm" ] && [ -L "$AFTER_GATEWAY/nucleus-vm" ]; then
  assert_pass "deployed links exist in both profiles before blacklisting"
else
  assert_fail "deployed links exist in both profiles before blacklisting" "a link was not deployed"
fi

write_registry '["nucleus-vm"]' '[]'
if run_linking true "$AFTER_CLI" "$AFTER_GATEWAY"; then
  assert_pass "registry linking runs after a name is blacklisted"
else
  assert_fail "registry linking runs after a name is blacklisted" "linking script failed"
fi

for skills_dir in "$AFTER_CLI" "$AFTER_GATEWAY"; do
  label="$(basename "$(dirname "$skills_dir")")"
  if [ ! -e "$skills_dir/nucleus-vm" ] && [ ! -L "$skills_dir/nucleus-vm" ] &&
    grep -Fxq 'nucleus-vm' "$skills_dir/.curator_suppressed"; then
    assert_pass "$label: a name blacklisted after deployment is unlinked and suppressed"
  else
    assert_fail "$label: a name blacklisted after deployment is unlinked and suppressed" "link survived or suppression is missing"
  fi
  if [ -L "$skills_dir/nucleus-policy" ]; then
    assert_pass "$label: an unblacklisted link survives a late blacklist"
  else
    assert_fail "$label: an unblacklisted link survives a late blacklist" "unblacklisted link was removed"
  fi
done

CASE_CLI="$TMP_ROOT/case-home/.hermes/skills"
CASE_GATEWAY="$TMP_ROOT/case-home/.hermes/profiles/gateway/skills"
mkdir -p "$(dirname "$CASE_CLI")" "$(dirname "$CASE_GATEWAY")"
for skills_dir in "$CASE_CLI" "$CASE_GATEWAY"; do
  mkdir -p "$skills_dir/risky/seed-by-category"
  printf '%s\n' 'name: seed-by-category' >"$skills_dir/risky/seed-by-category/SKILL.md"
  printf '%s\n' 'NUCLEUS-VM' 'RISKY' >"$skills_dir/.curator_suppressed"
done

write_registry '["NUCLEUS-VM"]' '["RISKY"]'
if run_linking true "$CASE_CLI" "$CASE_GATEWAY"; then
  assert_pass "registry linking runs with differently cased blacklist entries"
else
  assert_fail "registry linking runs with differently cased blacklist entries" "linking script failed"
fi

if [ -L "$CASE_CLI/nucleus-vm" ] && [ -L "$CASE_GATEWAY/nucleus-vm" ] &&
  [ -f "$CASE_CLI/risky/seed-by-category/SKILL.md" ] &&
  [ -f "$CASE_GATEWAY/risky/seed-by-category/SKILL.md" ]; then
  assert_pass "blacklist matching is case-sensitive in both profiles"
else
  assert_fail "blacklist matching is case-sensitive in both profiles" "a differently cased entry was matched"
fi

write_registry '["nucleus-vm"]' '["risky"]'
if run_linking true "$CASE_CLI" "$CASE_GATEWAY"; then
  assert_pass "registry linking runs with exact-case blacklist entries"
else
  assert_fail "registry linking runs with exact-case blacklist entries" "linking script failed"
fi

for skills_dir in "$CASE_CLI" "$CASE_GATEWAY"; do
  label="$(basename "$(dirname "$skills_dir")")"
  if grep -Fxq 'NUCLEUS-VM' "$skills_dir/.curator_suppressed" &&
    grep -Fxq 'nucleus-vm' "$skills_dir/.curator_suppressed"; then
    assert_pass "$label: exact-case suppression entry is appended"
  else
    assert_fail "$label: exact-case suppression entry is appended" "case-different entry blocked the exact match"
  fi
done

finish_tests
