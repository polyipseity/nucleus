#!/usr/bin/env bash
# Focused tests for Task 10 deferred decisions and the YAML extension addendum.
# The suite uses the same tally contract as the other tests/scripts suites.

set -euo pipefail

SCRIPT_DIR="$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd -P)"
REPO_ROOT="$(CDPATH='' cd -- "$SCRIPT_DIR/../.." && pwd -P)"
readonly SCRIPT_DIR REPO_ROOT
# shellcheck source=./test-lib.sh
. "$SCRIPT_DIR/test-lib.sh"

require_command check-jsonschema "channel schema checks need check-jsonschema"

_tmp="$(mktemp -d)"
trap 'rm -rf "$_tmp"' EXIT

section 1 "repository-owned YAML inventory"

_yaml_list="$(cd "$REPO_ROOT" && find . -name '*.yaml' -type f -not -path './.git/*' -print | LC_ALL=C sort)"
_yaml_bad=0
while IFS= read -r _yaml_file; do
  [ -n "$_yaml_file" ] || continue
  if [ "$_yaml_file" = './.sops.yaml' ]; then
    continue
  fi
  _yaml_bad=$((_yaml_bad + 1))
  assert_fail "no repo-owned .yaml remains: $_yaml_file" "rename to .yml or document an upstream-default exception"
done <<<"$_yaml_list"
if [ "$_yaml_bad" -eq 0 ]; then
  assert_pass "only .sops.yaml keeps the .yaml extension"
fi

section 2 "channel schemas reject misspelled keys"

SCHEMA="$REPO_ROOT/src/users/default/hermes/config.schema.json"
GATEWAY="$REPO_ROOT/src/users/default/hermes/profiles/gateway/config.yml"
readonly SCHEMA GATEWAY

if check-jsonschema --schemafile "$SCHEMA" "$GATEWAY" >"$_tmp/valid.log" 2>&1; then
  assert_pass "the shipped gateway profile validates against the channel schema"
else
  assert_fail "the shipped gateway profile validates against the channel schema" "$(cat "$_tmp/valid.log")"
fi

write_channel_fixture() {
  local _name="$1" _body="$2"
  cat >"$_tmp/$_name.yml" <<EOF
\$schema: $SCHEMA
platforms:
$_body
EOF
}

write_channel_fixture telegram-misspelled '  telegram:
    enabld: true
    allow_from: []
    group_allow_from: []
    group_allowed_chats: []
    extra:
      unauthorized_dm_behavior: pair'
write_channel_fixture discord-misspelled '  discord:
    enabled: true
    extra:
      allow_from: []
      allowed_roles: []
      allowed_channel: []
      require_mention: true
      require_admin_for_exec_approval: true
      allow_admin_from: []'
write_channel_fixture ntfy-misspelled '  ntfy:
    enable: true
    allow_from: []
    extra:
      markdown: true'
write_channel_fixture channel-misspelled '  telegra:
    enabled: true'

for _case in telegram-misspelled discord-misspelled ntfy-misspelled channel-misspelled; do
  if check-jsonschema --schemafile "$SCHEMA" "$_tmp/$_case.yml" >"$_tmp/$_case.log" 2>&1; then
    assert_fail "$_case is rejected by the channel schema" "validation passed"
  else
    assert_pass "$_case is rejected by the channel schema"
  fi
done

section 3 "recorded scope and repair guidance"

if grep -qF 'Workspace-scoped skills belong to project scope' \
  "$REPO_ROOT/.agents/skills/nucleus-harness/references/agents-and-skills.md"; then
  assert_pass "agents-and-skills records the workspace skill scope rule"
else
  assert_fail "agents-and-skills records the workspace skill scope rule" "missing rule text"
fi

if grep -qF 'repair a corrupt provisioned artifact' \
  "$REPO_ROOT/.agents/skills/nucleus-platform/references/nix-authoring.md" &&
  grep -qF 'rerun of the provision' \
    "$REPO_ROOT/.agents/skills/nucleus-platform/references/nix-authoring.md"; then
  assert_pass "nix-authoring records the hash-verified refetch repair path"
else
  assert_fail "nix-authoring records the hash-verified refetch repair path" "missing repair text"
fi

section 4 "YAML extension regression pattern"

if grep -qF 'run_yaml_extension_policy' \
  "$REPO_ROOT/src/scripts/checks/check-steps/12-repo-policy-pattern.sh" &&
  grep -qF 'yaml extension policy' \
    "$REPO_ROOT/src/scripts/checks/check-steps/12-repo-policy-pattern.ps1"; then
  assert_pass "step 12 has the YAML extension pattern in both twins"
else
  assert_fail "step 12 has the YAML extension pattern in both twins" "missing pattern in one twin"
fi

run_yaml_policy() {
  local fixture="$1" out="$2"
  (
    cd "$fixture" &&
      HOME="$fixture" NUCLEUS_REPO_ROOT="$fixture" bash -c '
        set -euo pipefail
        . "$1/src/scripts/checks/check-lib.sh"
        . "$1/src/scripts/checks/check-steps/12-repo-policy-pattern.sh"
        run_yaml_extension_policy false "$2"
      ' _ "$REPO_ROOT" "$fixture"
  ) >"$out" 2>&1
}

_policy_fixture="$_tmp/yaml-policy"
mkdir -p "$_policy_fixture"
(cd "$_policy_fixture" && git init -q)
printf 'a: 1\n' >"$_policy_fixture/bad.yaml"
if run_yaml_policy "$_policy_fixture" "$_tmp/untracked.log"; then
  assert_pass "step 12 ignores an untracked .yaml outside the repo inventory"
else
  assert_fail "step 12 ignores an untracked .yaml outside the repo inventory" "$(cat "$_tmp/untracked.log")"
fi

(cd "$_policy_fixture" && git add bad.yaml)
if run_yaml_policy "$_policy_fixture" "$_tmp/bad.log"; then
  assert_fail "step 12 rejects a tracked .yaml without an exception" "policy passed"
elif grep -qF "yaml extension policy: 'bad.yaml'" "$_tmp/bad.log"; then
  assert_pass "step 12 rejects a tracked .yaml without an exception"
else
  assert_fail "step 12 rejects a tracked .yaml without an exception" "$(cat "$_tmp/bad.log")"
fi

rm "$_policy_fixture/bad.yaml"
printf '# WHY: upstream default filename\na: 1\n' >"$_policy_fixture/good.yaml"
printf 'a: 1\n' >"$_policy_fixture/.sops.yaml"
(cd "$_policy_fixture" && git add good.yaml .sops.yaml)
if run_yaml_policy "$_policy_fixture" "$_tmp/good.log"; then
  assert_pass "step 12 accepts tracked .sops.yaml and an explicit exception comment"
else
  assert_fail "step 12 accepts tracked .sops.yaml and an explicit exception comment" "$(cat "$_tmp/good.log")"
fi

finish_tests
