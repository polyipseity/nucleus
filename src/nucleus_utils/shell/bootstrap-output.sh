# shellcheck shell=bash
# F1 output helper for scripts/bootstrap.sh only. Sourced library; no guard.
# WHY: bootstrap prints before uv exists, so it cannot use nucleus.core.output.
_BOOTSTRAP_ESC=$(printf '\033')
_BOOTSTRAP_RESET="${_BOOTSTRAP_ESC}[0m"

_bootstrap_colour_enabled() {
  local _bootstrap_stream="$1"
  if [ -n "${NO_COLOR:-}" ]; then
    return 1
  fi
  if [ -n "${CLICOLOR_FORCE:-}" ]; then
    return 0
  fi
  if [ -n "${FORCE_COLOR:-}" ] && [ "${FORCE_COLOR}" != 0 ]; then
    return 0
  fi
  if [ "${TERM:-}" = dumb ]; then
    return 1
  fi
  if [ "$_bootstrap_stream" = stderr ]; then
    [ -t 2 ]
  else
    [ -t 1 ]
  fi
}

bootstrap_say() {
  if _bootstrap_colour_enabled stdout; then
    printf '%s[1mbootstrap%s: %s\n' "$_BOOTSTRAP_ESC" "$_BOOTSTRAP_RESET" "$1"
  else
    printf 'bootstrap: %s\n' "$1"
  fi
}

bootstrap_error() {
  if _bootstrap_colour_enabled stderr; then
    printf '%s[1mbootstrap%s: %s[1m%s[31merror%s: %s\n' \
      "$_BOOTSTRAP_ESC" "$_BOOTSTRAP_RESET" "$_BOOTSTRAP_ESC" \
      "$_BOOTSTRAP_ESC" "$_BOOTSTRAP_RESET" "$1" >&2
  else
    printf 'bootstrap: error: %s\n' "$1" >&2
  fi
}
