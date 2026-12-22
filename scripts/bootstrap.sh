#!/usr/bin/env bash
# Hands nucleus bootstrap to Python. Kept because the machine this runs on has
# no Nix and may have no packaged nucleus command yet.

set -euo pipefail

SCRIPT_DIR=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
# shellcheck source=../src/nucleus_utils/shell/bash-guard.sh
. "$SCRIPT_DIR/../src/nucleus_utils/shell/bash-guard.sh"
bash_guard_require 3 2 bootstrap

# WHY: escalation belongs to this user-facing script layer, not to the Python
#   module it hands over to. The flow consumes this resolved command and
#   hard-errors on a step that needs one when it is empty.
_s6_privilege=''
if command -v sudo >/dev/null; then
  _s6_privilege="$(command -v sudo)"
fi
export NUCLEUS_PRIVILEGE_COMMAND="$_s6_privilege"

_s6_python=''
for _s6_candidate in python3.14 python3.13 python3.12 python3 python; do
  # check-suppress:suppression_doc: probing candidate interpreters; a missing one is expected and the next candidate is tried
  _s6_path="$(command -v "$_s6_candidate" 2>/dev/null || true)"
  [ -n "$_s6_path" ] || continue
  # check-suppress:suppression_doc: probing the candidate's version; an old interpreter is expected and the next candidate is tried
  if "$_s6_path" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 14) else 1)' >/dev/null 2>&1; then
    _s6_python="$_s6_path"
    break
  fi
done

if [ -z "$_s6_python" ]; then
  if command -v uv >/dev/null 2>&1; then
    exec uv run --locked --project "$SCRIPT_DIR/.." nucleus bootstrap "$@"
  fi
  printf '%s\n' "bootstrap: error: nucleus bootstrap needs Python 3.14 or newer, and uv is not available either." >&2
  printf '%s\n' "hint: install Python 3.14 or uv, then re-run this script." >&2
  exit 1
fi

# check-suppress:embedded-content: exception 2 (trivial static content) -- interpreter driver under 10 lines
exec "$_s6_python" -c 'import sys
sys.path.insert(0, sys.argv[1])
from nucleus import Invocation
from nucleus_bootstrap import main
raise SystemExit(main(Invocation("bootstrap", tuple(sys.argv[2:]), frozenset(), {})))' \
  "$SCRIPT_DIR/../src" "$@"
