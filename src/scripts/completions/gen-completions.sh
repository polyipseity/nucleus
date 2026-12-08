#!/usr/bin/env bash
# Generate the zsh completion files from the committed command spec, or with
# --check verify them. The owner is nucleus_check.completions.generate, which
# emits the bytes; this file only hands over, so hand-editing generated output
# stays the one prohibited act.
set -euo pipefail

# Resolve symlinks so SCRIPT_DIR works from Nix wrapper symlinks.
_self="$0"
if [ -h "$_self" ]; then
  _target="$(readlink "$_self")"
  case "$_target" in
  /*) _self="$_target" ;;
  *) _self="$(dirname "$_self")/$_target" ;;
  esac
fi
SCRIPT_DIR="$(CDPATH='' cd -- "$(dirname -- "$_self")" && pwd -P)"

# WHY python3 on PATH: the tree supplies it in every context that runs this.
exec python3 -c 'import sys; sys.path.insert(0, sys.argv[1]); from nucleus_check.completions.generate import main; raise SystemExit(main(tuple(sys.argv[2:])))' "$SCRIPT_DIR/../../.." "$@"
