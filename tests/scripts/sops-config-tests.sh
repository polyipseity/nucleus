#!/usr/bin/env bash
# Focused tests for .sops.yaml anchor names, alias references, recipient
# sequence shapes, and the machine key insertion marker.
#
# The name and alias checks are text-only because no executable enforcement
# point reads the anchor names: YAML resolves the aliases inside sops, and no
# other test or check asserts them. Those matches are anchored to YAML
# anchor/alias syntax, the literal marker line, or literal recipient and
# path_regex values, not prose or formatting. Anchor shapes are parsed with
# PyYAML so a scalar cannot pass as a sequence. Each failure names the
# declaration that is wrong.
set -euo pipefail

SCRIPT_DIR="$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd -P)"
# shellcheck source=test-lib.sh
. "$SCRIPT_DIR/test-lib.sh"

REPO_ROOT="${NUCLEUS_REPO_ROOT:-$(CDPATH='' cd -- "$SCRIPT_DIR/../.." && pwd -P)}"
readonly REPO_ROOT
SOPS_CONFIG="$REPO_ROOT/.sops.yaml"
readonly SOPS_CONFIG
MARKER='    # -- machine keys end; personal SSH backup key below --'
readonly MARKER

require_command grep "counting YAML aliases needs grep"
require_command python3 "anchor shapes are parsed with PyYAML"
if ! python3 -c "import yaml" 2>/dev/null; then
  assert_fail "prerequisite: PyYAML" "PyYAML is required to parse anchor shapes"
  finish_tests
fi
if [ ! -f "$SOPS_CONFIG" ]; then
  assert_fail "the sops config exists at $SOPS_CONFIG" "file is absent"
  finish_tests
fi

# count_fixed <literal> <file>: print the number of lines containing <literal>.
# grep returns 1 for zero matches (the expected red state) and 2 for a real
# read error; only the latter is passed back to the caller.
count_fixed() {
  local _count _rc=0
  _count="$(grep -cF -- "$1" "$2")" || _rc=$?
  if [ "$_rc" -gt 1 ]; then
    return "$_rc"
  fi
  printf '%s\n' "$_count"
}

expect_count() { # <label> <literal> <expected-count>
  local _label="$1" _literal="$2" _expected="$3" _actual
  _actual="$(count_fixed "$_literal" "$SOPS_CONFIG")"
  if [ "$_actual" -eq "$_expected" ]; then
    assert_pass "$_label"
  else
    assert_fail "$_label" "expected $_expected occurrence(s) of '$_literal', found $_actual"
  fi
}

# anchor_kind <anchor-name>: print the PyYAML type name of keys.<anchor-name>.
# An absent key prints "missing" so the assertion names what went away.
anchor_kind() {
  python3 -c "
import sys, yaml
cfg = yaml.safe_load(open(sys.argv[1]))
keys = cfg.get('keys') or {}
if sys.argv[2] in keys:
    print(type(keys[sys.argv[2]]).__name__)
else:
    print('missing')
" "$SOPS_CONFIG" "$1"
}

expect_sequence() { # <label> <anchor-name>
  local _label="$1" _kind
  _kind="$(anchor_kind "$2")"
  if [ "$_kind" = "list" ]; then
    assert_pass "$_label"
  else
    assert_fail "$_label" "expected a sequence at keys.$2, found $_kind"
  fi
}

expect_count "both creation_rules use the *age_primary alias" '*age_primary' 2
expect_count "both creation_rules use the *pgp_primary alias" '*pgp_primary' 2
expect_count "both creation_rules dereference the pgp sequence directly" 'pgp: *pgp_primary' 2
expect_count "the age_primary mapping key and anchor are declared once" 'age_primary: &age_primary' 1
expect_count "the pgp_primary mapping key and anchor are declared once" 'pgp_primary: &pgp_primary' 1
expect_sequence "the age_primary anchor holds a sequence" age_primary
expect_sequence "the pgp_primary anchor holds a sequence" pgp_primary
expect_count "the old age_devices anchor name is gone" 'age_devices' 0
expect_count "the old primary_gpg anchor name is gone" 'primary_gpg' 0
expect_count "the machine key insertion marker survives exactly once" "$MARKER" 1

# Recipients and path_regexes are data, not anchor names: a rename must not
# change any of them. Pin each value to one occurrence without pinning the
# machine keys a later registration inserts.
expect_count "the device age recipient is unchanged" 'age1sx4st6vwpgd56500379qjt3tnvnc5j9q5hmcuehxelu65q6ytvesmh06dk' 1
expect_count "the backup SSH age recipient is unchanged" 'age19swk9khuy2t2t7z6u5j7krj87l2t6t5m9wk7r7dnp6p4xcwz9ucq8zlxp7' 1
expect_count "the primary PGP recipient is unchanged" 'F45098829935F40E47717018FBA5C89B3E700B7339A67CD0E1AD1361C25E7CFD' 1
expect_count "the wallpaper path_regex is unchanged" 'path_regex: src[/\\]users[/\\].*[/\\]wallpapers[/\\]encrypted[/\\].*\.(gif|jpeg|jpg|png|sops|webp)$' 1
expect_count "the secrets path_regex is unchanged" 'path_regex: src[/\\]secrets[/\\].*\.yml$' 1

finish_tests
