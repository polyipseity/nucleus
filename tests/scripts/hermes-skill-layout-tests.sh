#!/usr/bin/env bash
# Nucleus skill bundles live in user scope; Hermes overlays them with relative links.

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

finish_tests
