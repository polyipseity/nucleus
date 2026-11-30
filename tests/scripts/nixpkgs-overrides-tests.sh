#!/usr/bin/env bash
# Tests for the temporary nixpkgs override mechanism (nixpkgs-next).
# Run with: bash tests/scripts/nixpkgs-overrides-tests.sh
set -euo pipefail

SCRIPT_DIR="$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd -P)"
# shellcheck source=./test-lib.sh
. "$SCRIPT_DIR/test-lib.sh"

REPO_ROOT="$(CDPATH='' cd -- "$SCRIPT_DIR/../.." && pwd -P)"
OVERRIDES="$REPO_ROOT/src/modules/packages/nixpkgs-overrides.nix"
INSTRUCTION="$REPO_ROOT/.agents/instructions/nixpkgs-overrides.instructions.md"

_t_override_file_exists() {
  if [ -f "$OVERRIDES" ]; then
    assert_pass "nixpkgs-overrides.nix exists"
  else
    assert_fail "nixpkgs-overrides.nix exists" "missing $OVERRIDES"
  fi
}

_t_mechanism_header_present() {
  local ok=1
  grep -q 'TEMPORARY nixpkgs overrides' "$OVERRIDES" || ok=0
  grep -q 'nixpkgs-next' "$OVERRIDES" || ok=0
  grep -q 'nixpkgs-overrides.instructions.md' "$OVERRIDES" || ok=0
  grep -q 'Build and validation' "$OVERRIDES" || ok=0
  grep -q 'stay in the tree even when empty' "$OVERRIDES" || ok=0
  if [ "$ok" -eq 1 ]; then
    assert_pass "nixpkgs-overrides.nix keeps the mechanism/discovery/removal header"
  else
    assert_fail "nixpkgs-overrides.nix header" "missing required discovery or removal text"
  fi
}

_t_imported_by_flake() {
  if grep -q 'nixpkgs-overrides.nix' "$REPO_ROOT/src/flake.nix"; then
    assert_pass "src/flake.nix imports the nixpkgs overrides module"
  else
    assert_fail "src/flake.nix imports nixpkgs-overrides.nix" "not referenced from src/flake.nix"
  fi
}

_t_discovery_points_present() {
  local ok=1
  [ -f "$INSTRUCTION" ] || ok=0
  grep -q 'nixpkgs-overrides.instructions.md' "$REPO_ROOT/AGENTS.md" || ok=0
  grep -q 'nixpkgs-overrides' "$REPO_ROOT/src/flake.nix" || ok=0
  grep -q 'nixpkgs-overrides' "$OVERRIDES" || ok=0
  if [ "$ok" -eq 1 ]; then
    assert_pass "all discovery points reference nixpkgs-overrides"
  else
    assert_fail "discovery points" "missing instruction, AGENTS bullet, or source reference"
  fi
}

# Each non-comment overlay entry must carry TEMPORARY, REMOVE WHEN, and WHY markers.
# An entry is a package assignment at four spaces, the first level inside the
# overlay attrset. Deeper bindings, such as a local `let` inside a recipe, are not
# entries and carry no marker requirement. An empty overlay is valid.
_overlay_entry_without_markers() { # < overlay text; prints the first offending entry
  local in_overlay=0
  local markers=""
  local line

  while IFS= read -r line || [ -n "$line" ]; do
    case "$line" in
    *'overlay = '*)
      in_overlay=1
      markers=""
      continue
      ;;
    esac
    [ "$in_overlay" -eq 1 ] || continue

    # End of overlay attrset (closing brace of the overlay value at module indent).
    if printf '%s\n' "$line" | grep -Eq '^  \};[[:space:]]*$'; then
      break
    fi

    case "$line" in
    *'# TEMPORARY'*)
      markers="${markers}T"
      ;;
    *'# REMOVE WHEN'*)
      markers="${markers}R"
      ;;
    *'# WHY'*)
      markers="${markers}W"
      ;;
    esac

    if printf '%s\n' "$line" | grep -Eq '^    [A-Za-z0-9._+-]+[[:space:]]*='; then
      case "$markers" in
      *T*R*W* | *T*W*R* | *R*T*W* | *R*W*T* | *W*T*R* | *W*R*T*) ;;
      *)
        printf '%s\n' "$line"
        return 0
        ;;
      esac
      markers=""
    fi
  done
}

_t_entries_have_required_markers() {
  local entry_line
  entry_line="$(_overlay_entry_without_markers <"$OVERRIDES")"
  if [ -z "$entry_line" ]; then
    assert_pass "every nixpkgs override entry has TEMPORARY, REMOVE WHEN, and WHY markers"
  else
    assert_fail "override entry markers" "missing required markers near: $entry_line"
  fi
}

_t_nested_let_binding_is_not_an_entry() {
  local entry_line
  entry_line="$(
    _overlay_entry_without_markers <<'NIX'
{ ... }:
{
  overlay = _final: prev: {
    # TEMPORARY: fixture entry.
    # REMOVE WHEN: never, this is only a fixture.
    # WHY: prove that a nested binding needs no marker block.
    pkg =
      let
        nextPkgs = nixpkgsNext.legacyPackages.${prev.stdenv.hostPlatform.system};
      in
      nextPkgs.callPackage ./pkg.nix { };
  };
}
NIX
  )"
  if [ -z "$entry_line" ]; then
    assert_pass "nested let bindings are not treated as override entries"
  else
    assert_fail "nested let bindings are not treated as override entries" \
      "nested binding flagged: $entry_line"
  fi
}

_t_unmarked_four_space_entry_is_detected() {
  local entry_line
  entry_line="$(
    _overlay_entry_without_markers <<'NIX'
{ ... }:
{
  overlay = _final: prev: {
    litellm = prev.callPackage ./litellm.nix { };
  };
}
NIX
  )"
  if [ "$entry_line" = "    litellm = prev.callPackage ./litellm.nix { };" ]; then
    assert_pass "unmarked four-space override entry is detected"
  else
    assert_fail "unmarked four-space override entry is detected" "got: $entry_line"
  fi
}

_t_override_file_exists
_t_mechanism_header_present
_t_imported_by_flake
_t_discovery_points_present
_t_entries_have_required_markers
_t_nested_let_binding_is_not_an_entry
_t_unmarked_four_space_entry_is_detected

finish_tests
