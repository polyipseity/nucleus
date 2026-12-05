#!/usr/bin/env bash
# Normalizes a coding-harness lifecycle event into a Hermes notification.
# Every harness (pi, opencode, Cursor, VS Code Copilot Chat) funnels its hook
# payload through here so formatting, channel selection and failure handling have
# one definition.
#
# Delivery goes through `hermes send`, which reuses the credentials and channel
# WHY: Hermes reads the upstream filename config.yaml; the repo source is config.yml.
# config the gateway already owns (~/.hermes/.env, ~/.hermes/config.yaml). nucleus
# stores no bot tokens of its own and needs no running gateway.
#
# Usage: nucleus-utils harness send-notification <harness> <event> [text] [--json]
#   harness  pi | opencode | cursor | copilot
#   event    needs-input | approval | done; error remains for existing callers
#   text     Optional body. When omitted, stdin is read: raw text, or a hook
#            JSON object from which a message field is extracted.
#   --json   Print one typed result document instead of keeping stdout empty.
#
# The `desktop` channel is reserved for the native OS notifier and never invokes
# Hermes; every other channel is a `hermes send` target. The JSON document is
# {version, harness, event, status, channels, delivered, failed, message} with
# status one of delivered, partial, dropped, disabled, or invalid.
#
# Always exits 0. A hook runner in some harnesses reads a non-zero exit as a
# denial, so a failed notification must never block the harness that emitted it.
#
# Config (~/.local/state/nucleus/config.json, `nucleus-config`):
#   harness-notify.enable    boolean, default true
#   harness-notify.channels  `desktop` and hermes send targets, default
#                            ["telegram", "ntfy", "discord"]; a channel the host
#                            has not set up fails delivery and warns
#   harness-notify.max-chars integer body cap, default 1200
#
# The other two gates live in their own entry points: `harness-approval.sources`
# (default ["prompt","hermes"], racing under 300/600 second bounds) answers tool
# calls, `harness-drive.enable` (default true) decides whether a queued prompt is
# injected after a finished turn.
set -euo pipefail

SCRIPT_DIR="$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd -P)"
# shellcheck source=../../lib/bash-guard.sh
. "$SCRIPT_DIR/../../lib/bash-guard.sh"
bash_guard_require 5 1 send-notification
# shellcheck source=../../lib/lib.sh
. "$SCRIPT_DIR/../../lib/lib.sh"
# WHY the shared library, not a log path: nucleus-logs owns the log root, the
# line format, and the append, so every notification lands where the gate's own
# decisions do.
# shellcheck source=../../lib/logs.sh
. "$SCRIPT_DIR/../../lib/logs.sh"
# shellcheck source=../../lib/harness-audit.sh
. "$SCRIPT_DIR/../../lib/harness-audit.sh"

_hn_start="$(harness_audit_now_ms)"

# _hn_audit <summary>: record this notification attempt.
# WHY best-effort: a notification is advisory, so a failed append warns and the
# delivery result stands.
_hn_audit() {
  if ! (
    _hn_audit_digest="$(printf '%s' "${_hn_stdin-}" | harness_audit_digest)" || exit 1
    _hn_audit_summary="$(printf '%s\n' "$1" | harness_audit_summary)"
    harness_audit_log notify "$_hn_harness" '' none '' '' \
      "$(($(harness_audit_now_ms) - _hn_start))" \
      "$_hn_audit_summary" "$_hn_audit_digest" ''
  ); then
    warn "could not write the harness audit log"
  fi
}

# --json is opt-in: Stop hooks read stdout as their own protocol document, so a
# notification printed by default would corrupt the caller's output.
_hn_json=0
_hn_args=()
for _hn_arg in "$@"; do
  case "$_hn_arg" in
  --json) _hn_json=1 ;;
  *) _hn_args+=("$_hn_arg") ;;
  esac
done
set -- "${_hn_args[@]}"

_hn_harness="${1-}"
_hn_event="${2-}"
_hn_text="${3-}"
_hn_channels_json='[]'
_hn_delivered=()
_hn_failed=()

_hn_json_array() {
  printf '%s\n' "$@" | jq -Rsc 'split("\n") | map(select(length > 0))'
}

_hn_emit() { # <status>
  [ "$_hn_json" -eq 1 ] || return 0
  local _hn_delivered_json _hn_failed_json
  _hn_delivered_json="$(_hn_json_array "${_hn_delivered[@]}")"
  _hn_failed_json="$(_hn_json_array "${_hn_failed[@]}")"
  if ! jq -cnM \
    --arg harness "$_hn_harness" --arg event "$_hn_event" \
    --arg status "$1" --arg message "${_hn_text-}" \
    --argjson channels "$_hn_channels_json" \
    --argjson delivered "$_hn_delivered_json" \
    --argjson failed "$_hn_failed_json" \
    '{version: 1, harness: $harness, event: $event, status: $status,
      channels: $channels, delivered: $delivered, failed: $failed,
      message: $message}'; then
    warn "could not render the notification document"
  fi
}

if [ -z "$_hn_harness" ] || [ -z "$_hn_event" ]; then
  warn "usage: nucleus-utils harness send-notification <harness> <event> [text]"
  _hn_emit "invalid"
  exit 0
fi

case "$_hn_event" in
done | needs-input | approval | error) ;;
*)
  warn "unknown event '$_hn_event': not notifying"
  _hn_emit "invalid"
  exit 0
  ;;
esac

# WHY: defaults are mirrored from nucleus_config.defaults (TEXT), the SSOT for
#   runtime toggles. Reading the file directly keeps this path usable from
#   harness hooks, which run outside any nucleus activation context.
_hn_defaults='{"enable":true,"channels":["telegram","ntfy","discord"],"max-chars":1200}'
_hn_user_config='{}'
if [ -f "$HOME/.local/state/nucleus/config.json" ]; then
  # WHY: an unreadable config takes the unparsable exit, message included, so
  #   both platforms report one string per action and `set -e` cannot kill a
  #   hook before it writes anything.
  if ! _hn_user_config="$(cat "$HOME/.local/state/nucleus/config.json")"; then
    warn "could not parse nucleus config: not notifying"
    _hn_emit "invalid"
    exit 0
  fi
fi
_hn_config="$(
  jq -c --argjson defaults "$_hn_defaults" --argjson user "$_hn_user_config" \
    '$defaults * ($user["harness-notify"] // {})' <<<'{}'
)" || {
  warn "could not parse nucleus config: not notifying"
  _hn_emit "invalid"
  exit 0
}

# WHY normalize here: the emitted document and the delivery loop must name the
# same channels, so a null config or a null/empty entry never becomes a target.
_hn_channels_json="$(jq -c '[(."channels" // [])[] | select(. != null and . != "")]' <<<"$_hn_config")" || {
  warn "could not parse nucleus config: not notifying"
  _hn_emit "invalid"
  exit 0
}

if [ "$(jq -r '.enable' <<<"$_hn_config")" != "true" ]; then
  _hn_emit "disabled"
  exit 0
fi

_hn_max_chars="$(jq -r '."max-chars"' <<<"$_hn_config")"

# Body: explicit argument wins, otherwise stdin (raw text or hook JSON).
if [ -z "$_hn_text" ] && [ ! -t 0 ]; then
  _hn_stdin="$(cat)"
  case "$_hn_stdin" in
  \{*)
    # A malformed payload is not an error: fall back to the raw text.
    if ! _hn_text="$(jq -r '.message // .prompt // .text // .tool_name // ""' <<<"$_hn_stdin" 2>/dev/null)"; then
      _hn_text="$_hn_stdin"
    fi
    ;;
  *)
    _hn_text="$_hn_stdin"
    ;;
  esac
fi

case "$_hn_event" in
done) _hn_label="finished" ;;
needs-input) _hn_label="needs input" ;;
approval) _hn_label="approval needed" ;;
error) _hn_label="error" ;;
esac

if [ -z "${_hn_text//[[:space:]]/}" ]; then
  _hn_text="$_hn_label"
fi
_hn_text="${_hn_text:0:_hn_max_chars}"

_hn_subject="[$_hn_harness] $_hn_label"

_hn_deliver_desktop() {
  local _hn_platform
  _hn_platform="$(uname -s)"
  case "$_hn_platform" in
  Darwin)
    if ! command -v osascript >/dev/null; then
      warn "osascript is not on PATH: desktop notification dropped"
      return 1
    fi
    # WHY argv, not interpolated AppleScript: a harness body with a quote or
    # backslash would otherwise become a syntax error in the notification.
    osascript -e 'on run argv' \
      -e 'display notification (item 2 of argv) with title (item 1 of argv)' \
      -e 'end run' "$_hn_subject" "$_hn_text" 1>&2
    ;;
  Linux)
    if ! command -v notify-send >/dev/null; then
      warn "notify-send is not on PATH: desktop notification dropped"
      return 1
    fi
    notify-send "$_hn_subject" "$_hn_text" 1>&2
    ;;
  *)
    warn "desktop notifications are unsupported on $_hn_platform"
    return 1
    ;;
  esac
}

_hn_hermes=""
if command -v hermes >/dev/null; then
  _hn_hermes="$(command -v hermes)"
fi

_hn_targets=()
while IFS= read -r _hn_target; do
  [ -n "$_hn_target" ] || continue
  _hn_targets+=("$_hn_target")
done < <(jq -r '.[]' <<<"$_hn_channels_json")

_hn_desktop_done=0
_hn_missing_hermes=0
for _hn_target in "${_hn_targets[@]}"; do
  if [ "$_hn_target" = "desktop" ]; then
    [ "$_hn_desktop_done" -eq 1 ] && continue
    _hn_desktop_done=1
    if _hn_deliver_desktop; then
      _hn_delivered+=("desktop")
    else
      _hn_failed+=("desktop")
    fi
    continue
  fi
  if [ -z "$_hn_hermes" ]; then
    _hn_failed+=("$_hn_target")
    _hn_missing_hermes=1
    continue
  fi
  if printf '%s\n' "$_hn_text" |
    "$_hn_hermes" send --to "$_hn_target" --subject "$_hn_subject" --file - --quiet; then
    _hn_delivered+=("$_hn_target")
  else
    _hn_failed+=("$_hn_target")
    warn "delivery to '$_hn_target' failed"
  fi
done

if [ "$_hn_missing_hermes" -eq 1 ]; then
  warn "hermes is not on PATH: notification dropped"
fi

if [ "${#_hn_delivered[@]}" -eq 0 ]; then
  _hn_audit "$_hn_label: notification dropped"
else
  _hn_audit "$_hn_label: $_hn_text"
fi

if [ "${#_hn_delivered[@]}" -gt 0 ] && [ "${#_hn_failed[@]}" -eq 0 ]; then
  _hn_emit "delivered"
elif [ "${#_hn_delivered[@]}" -gt 0 ]; then
  _hn_emit "partial"
else
  _hn_emit "dropped"
fi

exit 0
