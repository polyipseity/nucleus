#!/usr/bin/env bash
# Nucleus skill bundles live in project scope; Hermes overlays them with relative links.

set -Eeuo pipefail

SCRIPT_DIR="$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd -P)"
# shellcheck source=./test-lib.sh
. "$SCRIPT_DIR/test-lib.sh"

REPO_ROOT="$(CDPATH='' cd -- "$SCRIPT_DIR/../.." && pwd -P)"
readonly REPO_ROOT

section 1 "Hermes skill layout"

# The links keep their old names here; the registry replace comes later.
for topic in citation harness platform policy service vm; do
  name="nucleus-$topic"
  link_name="$name-reference"
  if test -f "$REPO_ROOT/.agents/skills/$name/SKILL.md"; then
    assert_pass "project skill exists: $name"
  else
    assert_fail "project skill exists: $name" "missing .agents/skills/$name/SKILL.md"
  fi

  if test ! -e "$REPO_ROOT/src/users/default/agents/skills/$link_name"; then
    assert_pass "user skill removed: $name"
  else
    assert_fail "user skill removed: $name" "src/users/default/agents/skills/$link_name still exists"
  fi

  link="$REPO_ROOT/src/users/default/hermes/skills/$link_name"
  if test -L "$link"; then
    assert_pass "hermes skill symlink exists: $name"
  else
    assert_fail "hermes skill symlink exists: $name" "missing symlink $link"
  fi

  if test "$(readlink "$link" 2>/dev/null)" = "../../../../../.agents/skills/$name"; then
    assert_pass "hermes skill symlink is relative: $name"
  else
    assert_fail "hermes skill symlink is relative: $name" "got '$(readlink "$link" 2>/dev/null)'"
  fi
done

_entries=0
if [ -d "$REPO_ROOT/src/users/default/hermes/skills" ]; then
  _entries="$(find "$REPO_ROOT/src/users/default/hermes/skills" -mindepth 1 -maxdepth 1 | wc -l | tr -d ' ')"
fi
if [ "$_entries" = 6 ]; then
  assert_pass "hermes skills directory holds exactly six entries"
else
  assert_fail "hermes skills directory holds exactly six entries" "found $_entries"
fi

section 2 "Hermes activation skill names"

# Text-only assertion: no apply runs in this suite, the paths are Nix syntax
# markers, a failure names the wrong loop target, and no other check compares
# the CLI and gateway targets.
_module="$REPO_ROOT/src/modules/hermes-agent.nix"
for wiring in cli_guard cli_target gateway_target skill_source; do
  case "$wiring" in
  cli_guard)
    # shellcheck disable=SC2016 # reason: the pattern is literal Nix source text, not a shell expansion
    pattern='        if [ ! -e "$HOME/.hermes/skills/${name}-reference" ] && [ ! -L "$HOME/.hermes/skills/${name}-reference" ]; then'
    ;;
  cli_target)
    # shellcheck disable=SC2016 # reason: the pattern is literal Nix source text, not a shell expansion
    pattern='          "$_seed" "$HOME/.hermes/skills/${name}-reference" "$_skill_source" "${hostName}"'
    ;;
  gateway_target)
    # shellcheck disable=SC2016 # reason: the pattern is literal Nix source text, not a shell expansion
    pattern='        "$_seed" "$HOME/.hermes/profiles/gateway/skills/${name}" "$_skill_source" "${hostName}"'
    ;;
  skill_source)
    # shellcheck disable=SC2016 # reason: the pattern is literal Nix source text, not a shell expansion
    pattern='        _skill_source=".agents/skills/${name}"'
    ;;
  esac
  if grep -Fqx -- "$pattern" "$_module"; then
    assert_pass "activation $wiring matches the skill name split"
  else
    assert_fail "activation $wiring matches the skill name split" "missing exact line: $pattern"
  fi
done

finish_tests
