#!/usr/bin/env bash
# Hands nucleus bootstrap to Python. Kept because the machine this runs on has
# no Nix and may have no packaged nucleus command yet.

set -euo pipefail

SCRIPT_DIR=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
# shellcheck source=../src/nucleus_utils/shell/bash-guard.sh
. "$SCRIPT_DIR/../src/nucleus_utils/shell/bash-guard.sh"
bash_guard_require 3 2 bootstrap
# shellcheck source=../src/nucleus_utils/shell/bootstrap-output.sh
. "$SCRIPT_DIR/../src/nucleus_utils/shell/bootstrap-output.sh"

# Help grammar mirrors: scripts/bootstrap.ps1, src/nucleus_bootstrap/cli.py,
# and scripts/apply.py.
_s6_strict=false
if [ "$#" -gt 0 ] && [ "$1" = "--non-interactive" ]; then
  _s6_strict=true
  shift
fi
for _s6_arg in "$@"; do
  if [ "$_s6_arg" = "--non-interactive" ]; then
    bootstrap_error "unknown option '--non-interactive'"
    IFS= read -r _s6_usage <"$SCRIPT_DIR/../src/nucleus_bootstrap/usage.txt"
    printf '%s\n' "$_s6_usage" >&2
    exit 2
  fi
done

_s6_help_target() {
  _s6_command=''
  while [ "$#" -gt 0 ]; do
    case "$1" in
    -h | --help)
      if [ "$_s6_command" = deps ]; then
        printf '%s\n' deps
      else
        printf '%s\n' bootstrap
      fi
      return 0
      ;;
    --with-check-deps | --force-admin | --verbose) ;;
    deps)
      if [ -n "$_s6_command" ]; then
        return 1
      fi
      _s6_command=deps
      ;;
    apply)
      if [ -n "$_s6_command" ]; then
        return 1
      fi
      shift
      if [ "$#" -eq 1 ] && { [ "$1" = --help ] || [ "$1" = -h ]; }; then
        printf '%s\n' apply
        return 0
      fi
      return 1
      ;;
    *) return 1 ;;
    esac
    shift
  done
  return 1
}

_s6_help=$(_s6_help_target "$@") || _s6_help=''
case "$_s6_help" in
bootstrap)
  cat "$SCRIPT_DIR/../src/nucleus_bootstrap/usage.txt"
  printf '%s\n' '  --non-interactive  Forbid privilege prompts (equivalent to NUCLEUS_NONINTERACTIVE=1).'
  exit 0
  ;;
deps)
  cat "$SCRIPT_DIR/../src/nucleus_bootstrap/deps-usage.txt"
  printf '%s\n' '  --non-interactive  Forbid privilege prompts (equivalent to NUCLEUS_NONINTERACTIVE=1).'
  exit 0
  ;;
apply)
  cat "$SCRIPT_DIR/../src/nucleus_apply/usage.txt"
  printf '%s\n' '  --non-interactive  Forbid privilege prompts (equivalent to NUCLEUS_NONINTERACTIVE=1).'
  exit 0
  ;;
esac

if [ "$_s6_strict" = true ]; then
  export NUCLEUS_NONINTERACTIVE=1
fi

_s6_verbose=false
_s6_scanning=true
for _s6_arg in "$@"; do
  if [ "$_s6_scanning" != true ]; then
    break
  fi
  case "$_s6_arg" in
  apply) _s6_scanning=false ;;
  --verbose) _s6_verbose=true ;;
  esac
done

_s6_problems=0

_s6_problem() {
  bootstrap_error "$1"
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
  bootstrap_error "bootstrap stopped after $_s6_problems problems"
  exit 1
fi

_s6_uv_bin_dir="$HOME/.local/bin"
export UV_INSTALL_DIR="$_s6_uv_bin_dir"

_s6_uv=''
# check-suppress:suppression_doc: probing for uv; an absent uv triggers the pinned installer
_s6_uv="$(command -v uv 2>/dev/null || true)"

_s6_read_uv_version() {
  _s6_probe="$1"
  _s6_uv_version_out=''
  _s6_uv_probe_status=0
  # check-suppress:suppression_doc: probing uv version; a broken uv is reported before install
  _s6_uv_version_out="$("$_s6_probe" --version 2>&1)" || _s6_uv_probe_status=$?
  _s6_uv_installed="$(printf '%s\n' "$_s6_uv_version_out" | awk 'NR==1 {print $2}')"
  if [ "$_s6_uv_probe_status" -ne 0 ] || [ -z "$_s6_uv_installed" ]; then
    bootstrap_error "uv was found at $_s6_probe but its version could not be read: $_s6_uv_version_out"
    exit 1
  fi
}

_s6_uv_installed=''
if [ -n "$_s6_uv" ]; then
  _s6_read_uv_version "$_s6_uv"
fi

_s6_install_uv() {
  _s6_installer_url="https://astral.sh/uv/${_s6_uv_version}/install.sh"
  _s6_installer_status=0
  _s6_installer_output=''
  # check-suppress:suppression_doc: uv installer exit code is checked; its own output is the progress report
  if [ "$_s6_verbose" = true ]; then
    "$_s6_curl" -LsSf "$_s6_installer_url" | sh || _s6_installer_status=$?
  else
    _s6_installer_output="$(
      {
        "$_s6_curl" -LsSf "$_s6_installer_url" | sh
      } 2>&1 | tail -n 20 | tail -c 4096 | iconv -f UTF-8 -t UTF-8 -c
    )" || _s6_installer_status=$?
  fi
  if [ "$_s6_installer_status" -ne 0 ]; then
    bootstrap_error "uv installer failed for $_s6_installer_url"
    if [ "$_s6_verbose" != true ]; then
      if [ -n "$_s6_installer_output" ]; then
        printf '%s\n' "$_s6_installer_output" |
          while IFS= read -r _s6_tail_line || [ -n "$_s6_tail_line" ]; do
            printf 'bootstrap: %s\n' "$_s6_tail_line" >&2
          done
      fi
      printf 'bootstrap: run again with --verbose for full output\n' >&2
    fi
    exit 1
  fi
  export PATH="$_s6_uv_bin_dir:$PATH"
}

_s6_needs_install=false
if [ -z "$_s6_uv" ]; then
  bootstrap_say "uv $_s6_uv_version missing; installing"
  _s6_needs_install=true
elif ! _s6_version_ge "$_s6_uv_installed" "$_s6_uv_version"; then
  bootstrap_say "uv $_s6_uv_installed at $_s6_uv; older than required $_s6_uv_version, installing"
  _s6_needs_install=true
fi

if [ "$_s6_needs_install" = true ]; then
  _s6_install_uv
  # check-suppress:suppression_doc: probing for the installed uv; a missing post-install uv is reported below
  _s6_uv="$(command -v uv 2>/dev/null || true)"
  if [ -z "$_s6_uv" ]; then
    if [ -x "$_s6_uv_bin_dir/uv" ]; then
      _s6_uv="$_s6_uv_bin_dir/uv"
    else
      bootstrap_error "uv was installed but was not found at $_s6_uv_bin_dir"
      exit 1
    fi
  fi
  _s6_read_uv_version "$_s6_uv"
  if ! _s6_version_ge "$_s6_uv_installed" "$_s6_uv_version"; then
    bootstrap_error "uv $_s6_uv_installed at $_s6_uv is older than required $_s6_uv_version after install"
    exit 1
  fi
  _s6_after="uv $_s6_uv_installed installed at $_s6_uv"
  if _s6_version_gt "$_s6_uv_installed" "$_s6_uv_version"; then
    _s6_after="$_s6_after; newer than required $_s6_uv_version"
  fi
  bootstrap_say "$_s6_after"
else
  _s6_ready="uv $_s6_uv_installed ready at $_s6_uv"
  if _s6_version_gt "$_s6_uv_installed" "$_s6_uv_version"; then
    _s6_ready="$_s6_ready; newer than required $_s6_uv_version"
  fi
  bootstrap_say "$_s6_ready"
fi

exec "$_s6_uv" run --locked --project "$SCRIPT_DIR/.." nucleus bootstrap "$@"
