#!/usr/bin/env bash
# Tests for rumdl's managed global config: the owner's exact TOML block, the
# method-1 symlink deployed by the symlinks seed-writable verb, and the first-level
# per-user overlay selector. The apply simulation uses a temp HOME and a temp
# fixture repo; no production user directory is ever modified.
#
# Run with: bash tests/scripts/rumdl-config-tests.sh
set -euo pipefail

SCRIPT_DIR="$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd -P)"
# shellcheck source=./test-lib.sh
. "$SCRIPT_DIR/test-lib.sh"

REPO_ROOT="$(CDPATH='' cd -- "$SCRIPT_DIR/../.." && pwd -P)"
readonly REPO_ROOT
CONFIG_FILE="$REPO_ROOT/src/users/default/rumdl/rumdl.toml"
readonly CONFIG_FILE
RESOLVER="$REPO_ROOT/src/scripts/lib/resolve-user-config.sh"
readonly RESOLVER

EXPECTED_SCHEMA_LINE='#:schema https://raw.githubusercontent.com/SchemaStore/schemastore/master/src/schemas/json/rumdl.json'
readonly EXPECTED_SCHEMA_LINE
EXPECTED_DISABLE_LINE='disable = ["MD013", "MD033"]'
readonly EXPECTED_DISABLE_LINE

TMP_HOME="$(CDPATH='' cd -- "$(mktemp -d)" && pwd -P)"
readonly TMP_HOME
trap 'rm -rf "$TMP_HOME"' EXIT

config_key_count() { # <key>
  awk -v key="$1" '$0 ~ "^" key "[[:space:]]*=" { count++ } END { print count + 0 }' "$CONFIG_FILE"
}

md007_indent() {
  awk '
    $0 == "[MD007]" { in_section = 1; next }
    /^\[/ { in_section = 0 }
    in_section && /^indent[[:space:]]*=/ { sub(/^[^=]*=[[:space:]]*/, ""); print; exit }
  ' "$CONFIG_FILE"
}

resolve_for_user() { # <username>
  # shellcheck disable=SC2016 # reason: the resolver runs in a fresh shell, so $1 and $2 must be expanded there from its positional arguments
  env HOME="$TMP_HOME" NUCLEUS_REPO_ROOT="$FIXTURE_REPO" bash -c '
    . "$1"
    resolve_user_config_file "$2" rumdl rumdl.toml
  ' _ "$RESOLVER" "$1"
}

section "rumdl-config" "owner config block"

if [ ! -f "$CONFIG_FILE" ]; then
  assert_fail "rumdl config exists in the default user tree" "missing: $CONFIG_FILE"
  finish_tests
fi
assert_pass "rumdl config exists in the default user tree"

first_line="$(head -n 1 "$CONFIG_FILE")"
if [ "$first_line" = "$EXPECTED_SCHEMA_LINE" ]; then
  assert_pass "rumdl config starts with the owner's schema line"
else
  assert_fail "rumdl config starts with the owner's schema line" "got [$first_line]"
fi

last_two_hex="$(tail -c 2 "$CONFIG_FILE" | od -An -v -tx1 | tr -d '[:space:]')"
case "$last_two_hex" in
0a0a | 0d0a)
  assert_fail "rumdl config ends with exactly one newline" "last two bytes [$last_two_hex]"
  ;;
??0a)
  assert_pass "rumdl config ends with exactly one newline"
  ;;
*)
  assert_fail "rumdl config ends with exactly one newline" "last two bytes [$last_two_hex]"
  ;;
esac

disable_count="$(config_key_count disable)"
if [ "$disable_count" = "1" ] && grep -Fxq "$EXPECTED_DISABLE_LINE" "$CONFIG_FILE"; then
  assert_pass "disable names exactly MD013 and MD033"
else
  assert_fail "disable names exactly MD013 and MD033" "disable entries=$disable_count; expected [$EXPECTED_DISABLE_LINE]"
fi

indent_value="$(md007_indent)"
if [ "$indent_value" = "4" ]; then
  assert_pass "[MD007] indent is 4"
else
  assert_fail "[MD007] indent is 4" "got [$indent_value]"
fi

include_count="$(config_key_count include)"
_expected_extensions=('"**/*.md"' '"**/*.mdoc"' '"**/*.mdown"' '"**/*.mdx"' '"**/*.mkd"' '"**/*.mkdn"' '"**/*.markdown"' '"**/*.rmd"')
_missing_ext=0
for _ext in "${_expected_extensions[@]}"; do
  grep -Fq "$_ext" "$CONFIG_FILE" || _missing_ext=1
done
if [ "$include_count" = "1" ] && [ "$_missing_ext" -eq 0 ]; then
  assert_pass "include lists all eight markdown extensions"
else
  assert_fail "include lists all eight markdown extensions" "include entries=$include_count; missing extension or unexpected format"
fi

gitignore_count="$(config_key_count respect-gitignore)"
if [ "$gitignore_count" = "1" ] && grep -Fxq 'respect-gitignore = true' "$CONFIG_FILE"; then
  assert_pass "respect-gitignore is true"
else
  assert_fail "respect-gitignore is true" "respect-gitignore entries=$gitignore_count"
fi

section "rumdl-config" "apply simulation and overlay"

deployed_config="$TMP_HOME/.config/rumdl/rumdl.toml"
seed_output="$(env HOME="$TMP_HOME" NUCLEUS_REPO_ROOT="$REPO_ROOT" NUCLEUS_HOST=nucleus \
  PYTHONPATH="$REPO_ROOT/src" python -c '
import sys

from nucleus_utils import symlinks

raise SystemExit(symlinks.run(("seed-writable", *sys.argv[1:])))
' "$deployed_config" "src/users/default/rumdl/rumdl.toml" 2>&1)" && seed_rc=0 || seed_rc=$?
if [ "$seed_rc" -eq 0 ]; then
  assert_pass "the seed-writable verb deploys the rumdl config into a temp home"
else
  assert_fail "the seed-writable verb deploys the rumdl config into a temp home" "rc=$seed_rc: $seed_output"
fi

if [ -d "$TMP_HOME/.config/rumdl" ]; then
  assert_pass "apply activation creates the rumdl parent directory"
else
  assert_fail "apply activation creates the rumdl parent directory" "missing: $TMP_HOME/.config/rumdl"
fi

if [ -L "$deployed_config" ]; then
  assert_pass "deployed ~/.config/rumdl/rumdl.toml is a symlink"
else
  assert_fail "deployed ~/.config/rumdl/rumdl.toml is a symlink" "not a symlink: $deployed_config"
fi

deployed_target="$(readlink "$deployed_config" 2>/dev/null || true)"
if [ "$deployed_target" = "$CONFIG_FILE" ]; then
  assert_pass "deployed config resolves into the managed repo file"
else
  assert_fail "deployed config resolves into the managed repo file" "got [$deployed_target]; expected [$CONFIG_FILE]"
fi

if cmp -s "$deployed_config" "$CONFIG_FILE"; then
  assert_pass "deployed config content matches the managed repo file"
else
  assert_fail "deployed config content matches the managed repo file" "content differs at $deployed_config"
fi

FIXTURE_REPO="$TMP_HOME/fixture-repo"
readonly FIXTURE_REPO
mkdir -p "$FIXTURE_REPO/src/users/default/rumdl" "$FIXTURE_REPO/src/users/test-user/rumdl"
printf 'marker\n' >"$FIXTURE_REPO/src/flake.nix"
cp "$CONFIG_FILE" "$FIXTURE_REPO/src/users/default/rumdl/rumdl.toml"
printf '# fixture override marker\n' >"$FIXTURE_REPO/src/users/test-user/rumdl/rumdl.toml"

override_path="$(resolve_for_user test-user)"
if [ "$override_path" = "$FIXTURE_REPO/src/users/test-user/rumdl/rumdl.toml" ]; then
  assert_pass "fixture user's rumdl.toml wins over the default through the selector"
else
  assert_fail "fixture user's rumdl.toml wins over the default through the selector" "got [$override_path]"
fi

if grep -Fxq '# fixture override marker' "$override_path"; then
  assert_pass "selected override carries the fixture user's content"
else
  assert_fail "selected override carries the fixture user's content" "marker absent from $override_path"
fi

default_path="$(resolve_for_user fixture-without-override)"
if [ "$default_path" = "$FIXTURE_REPO/src/users/default/rumdl/rumdl.toml" ]; then
  assert_pass "a user without an override falls back to the default config"
else
  assert_fail "a user without an override falls back to the default config" "got [$default_path]"
fi

finish_tests
