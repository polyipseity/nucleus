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

_s6_problems=0

_s6_problem() {
  printf '%s\n' "bootstrap: error: $1" >&2
  _s6_problems=$((_s6_problems + 1))
}

_s6_version_ge() {
  # Returns 0 when $1 >= $2 (dot-separated numeric versions).
  awk -v a="$1" -v b="$2" 'BEGIN {
    na = split(a, pa, ".")
    nb = split(b, pb, ".")
    n = na > nb ? na : nb
    for (i = 1; i <= n; i++) {
      va = (i <= na) ? pa[i] + 0 : 0
      vb = (i <= nb) ? pb[i] + 0 : 0
      if (va > vb) { exit 0 }
      if (va < vb) { exit 1 }
    }
    exit 0
  }'
}

_s6_version_gt() {
  # Returns 0 when $1 > $2 (dot-separated numeric versions).
  awk -v a="$1" -v b="$2" 'BEGIN {
    na = split(a, pa, ".")
    nb = split(b, pb, ".")
    n = na > nb ? na : nb
    for (i = 1; i <= n; i++) {
      va = (i <= na) ? pa[i] + 0 : 0
      vb = (i <= nb) ? pb[i] + 0 : 0
      if (va > vb) { exit 0 }
      if (va < vb) { exit 1 }
    }
    exit 1
  }'
}

_s6_curl=''
# check-suppress:suppression_doc: probing for curl; an absent curl is reported as a prerequisite problem
_s6_curl="$(command -v curl 2>/dev/null || true)"
if [ -z "$_s6_curl" ]; then
  _s6_problem "curl is required but was not found on PATH"
else
  # check-suppress:suppression_doc: probing curl behavior; a broken curl is reported as a prerequisite problem
  if ! "$_s6_curl" --version >/dev/null 2>&1; then
    _s6_problem "curl was found at $_s6_curl but 'curl --version' failed"
  fi
fi

_s6_env_file="$SCRIPT_DIR/bootstrap.posix.env"
_s6_uv_version=''
if [ ! -f "$_s6_env_file" ]; then
  _s6_problem "missing bootstrap pin file: $_s6_env_file"
else
  while IFS= read -r _s6_line || [ -n "$_s6_line" ]; do
    case "$_s6_line" in
    NUCLEUS_UV_VERSION=*) _s6_uv_version="${_s6_line#NUCLEUS_UV_VERSION=}" ;;
    esac
  done <"$_s6_env_file"
  if [ -z "$_s6_uv_version" ]; then
    _s6_problem "NUCLEUS_UV_VERSION is missing in $_s6_env_file"
  fi
fi

if [ "$_s6_problems" -gt 0 ]; then
  printf '%s\n' "bootstrap: error: bootstrap stopped after $_s6_problems problems" >&2
  exit 1
fi

_s6_uv=''
# check-suppress:suppression_doc: probing for uv; an absent uv triggers the pinned installer
_s6_uv="$(command -v uv 2>/dev/null || true)"

_s6_uv_installed=''
if [ -n "$_s6_uv" ]; then
  # check-suppress:suppression_doc: probing uv version; a broken uv is reported before install
  _s6_uv_version_out="$("$_s6_uv" --version 2>&1 || true)"
  _s6_uv_installed="$(printf '%s\n' "$_s6_uv_version_out" | awk 'NR==1 {print $2}')"
  if [ -z "$_s6_uv_installed" ]; then
    printf '%s\n' "bootstrap: error: uv was found at $_s6_uv but its version could not be read: $_s6_uv_version_out" >&2
    exit 1
  fi
fi

_s6_install_uv() {
  _s6_installer_url="https://astral.sh/uv/${_s6_uv_version}/install.sh"
  # check-suppress:suppression_doc: uv installer exit code is checked; its own output is the progress report
  if ! curl -LsSf "$_s6_installer_url" | sh; then
    printf '%s\n' "bootstrap: error: uv installer failed for $_s6_installer_url" >&2
    exit 1
  fi
  export PATH="$HOME/.local/bin:$PATH"
}

_s6_needs_install=false
if [ -z "$_s6_uv" ]; then
  printf '%s\n' "bootstrap: uv $_s6_uv_version missing; installing"
  _s6_needs_install=true
elif ! _s6_version_ge "$_s6_uv_installed" "$_s6_uv_version"; then
  printf '%s\n' "bootstrap: uv $_s6_uv_installed at $_s6_uv; older than required $_s6_uv_version, installing"
  _s6_needs_install=true
fi

if [ "$_s6_needs_install" = true ]; then
  _s6_install_uv
  # check-suppress:suppression_doc: probing for the installed uv; a missing post-install uv is reported below
  _s6_uv="$(command -v uv 2>/dev/null || true)"
  if [ -z "$_s6_uv" ]; then
    printf '%s\n' "bootstrap: error: uv was installed but was not found on PATH" >&2
    exit 1
  fi
  # check-suppress:suppression_doc: probing installed uv version; a broken post-install uv is reported below
  _s6_uv_version_out="$("$_s6_uv" --version 2>&1 || true)"
  _s6_uv_installed="$(printf '%s\n' "$_s6_uv_version_out" | awk 'NR==1 {print $2}')"
  if [ -z "$_s6_uv_installed" ]; then
    printf '%s\n' "bootstrap: error: uv was installed but its version could not be read: $_s6_uv_version_out" >&2
    exit 1
  fi
  if ! _s6_version_ge "$_s6_uv_installed" "$_s6_uv_version"; then
    printf '%s\n' "bootstrap: error: uv $_s6_uv_installed at $_s6_uv is older than required $_s6_uv_version after install" >&2
    exit 1
  fi
  _s6_after="bootstrap: uv $_s6_uv_installed installed at $_s6_uv"
  if _s6_version_gt "$_s6_uv_installed" "$_s6_uv_version"; then
    _s6_after="$_s6_after; newer than required $_s6_uv_version"
  fi
  printf '%s\n' "$_s6_after"
else
  _s6_ready="bootstrap: uv $_s6_uv_installed ready at $_s6_uv"
  if _s6_version_gt "$_s6_uv_installed" "$_s6_uv_version"; then
    _s6_ready="$_s6_ready; newer than required $_s6_uv_version"
  fi
  printf '%s\n' "$_s6_ready"
fi

exec uv run --locked --project "$SCRIPT_DIR/.." nucleus bootstrap "$@"
