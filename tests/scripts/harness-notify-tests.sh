#!/usr/bin/env bash
# Test: send-notification.sh event normalization, channel fan-out, config gating,
# stdin payload extraction, body cap, and best-effort exit status.
#
# The Hermes CLI is replaced by a recording stub on PATH so the suite asserts the
# exact delivery contract every harness hook depends on, without sending anything.

set -euo pipefail

SCRIPT_DIR="$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd -P)"
# shellcheck source=./test-lib.sh
. "$SCRIPT_DIR/test-lib.sh"

NOTIFY="$SCRIPT_DIR/../../src/scripts/notify/harness/send-notification.sh"
NOTIFY_PS1="$SCRIPT_DIR/../../src/scripts/notify/harness/send-notification.ps1"

require_command mktemp "temporary directories for the recording stub"
require_command pwsh "the PowerShell twin's default channels are asserted by running it"

TMPDIR_ROOT="$(mktemp -d)"
trap 'rm -rf "$TMPDIR_ROOT"' EXIT

# Recording stub: writes each invocation's argv (NUL-separated) and stdin body to
# $HARNESS_NOTIFY_LOG so assertions can inspect exactly what would be delivered.
mkdir -p "$TMPDIR_ROOT/bin"
cat >"$TMPDIR_ROOT/bin/hermes" <<'STUB'
#!/usr/bin/env bash
{
  printf 'ARGV'
  for _arg in "$@"; do printf '\037%s' "$_arg"; done
  printf '\n'
  printf 'BODY'
  _body="$(cat)"
  printf '\037%s\n' "$_body"
} >>"$HARNESS_NOTIFY_LOG"
STUB
chmod +x "$TMPDIR_ROOT/bin/hermes"
export HARNESS_NOTIFY_LOG="$TMPDIR_ROOT/hermes.log"

write_config() {
  mkdir -p "$TMPDIR_ROOT/home/.local/state/nucleus"
  printf '%s\n' "$1" >"$TMPDIR_ROOT/home/.local/state/nucleus/config.json"
}

run_notify() {
  # Args: <stdin-text> <harness> <event> [text...]
  local _stdin="$1"
  shift
  printf '%s' "$_stdin" | HOME="$TMPDIR_ROOT/home" PATH="$TMPDIR_ROOT/bin:$PATH" \
    bash "$NOTIFY" "$@"
}

reset_log() { : >"$HARNESS_NOTIFY_LOG"; }

# Desktop contract fixture: PATH carries a recording osascript but no hermes, so
# a desktop delivery can only pass if the implementation never consults Hermes.
DESKTOP_BIN="$TMPDIR_ROOT/desktop-bin"
HARNESS_DESKTOP_LOG="$TMPDIR_ROOT/desktop.log"
export HARNESS_DESKTOP_LOG
mkdir -p "$DESKTOP_BIN"
cat >"$DESKTOP_BIN/osascript" <<'DESKTOP_STUB'
#!/usr/bin/env bash
# Simulates osascript writing its own status line to stdout; the hook's JSON
# document must still be the only thing on stdout.
# The opt-in failure switch exercises desktop delivery failure without Hermes.
if [ -n "${HARNESS_NOTIFY_DESKTOP_FAIL-}" ]; then
  exit 1
fi
printf 'osascript noise\n'
{
  printf 'ARGS'
  for _arg in "$@"; do printf '\037%s' "$_arg"; done
  printf '\n'
} >>"$HARNESS_DESKTOP_LOG"
DESKTOP_STUB
chmod +x "$DESKTOP_BIN/osascript"
# Symlink the tools the hook and its audit path need, but never hermes: the
# restricted PATH below must prove desktop delivery works with no Hermes at all.
for _desktop_tool in bash pwsh jq cat date dirname uname shasum sha256sum cut od tr sed wc mkdir mktemp mv; do
  _desktop_tool_path="$(command -v "$_desktop_tool")" || continue
  [ -n "$_desktop_tool_path" ] && ln -s "$_desktop_tool_path" "$DESKTOP_BIN/$_desktop_tool"
done
# notify-send is the Linux backend. The recording stub keeps the delivery
# contract host-independent, so a runner without a desktop bus still exercises
# the same argv boundary. The real tool is provisioned for runtime use.
cat >"$DESKTOP_BIN/notify-send" <<'NOTIFY_SEND_STUB'
#!/usr/bin/env bash
{
  printf 'ARGS'
  for _arg in "$@"; do printf '\037%s' "$_arg"; done
  printf '\n'
} >>"$HARNESS_DESKTOP_LOG"
if [ -n "${HARNESS_NOTIFY_DESKTOP_FAIL-}" ]; then
  exit 1
fi
printf 'notify-send noise\n'
NOTIFY_SEND_STUB
chmod +x "$DESKTOP_BIN/notify-send"

_hermes_on_desktop_path="$(env PATH="$DESKTOP_BIN:/usr/bin:/bin" bash -c 'command -v hermes')" || _hermes_on_desktop_path=''
if [ -n "$_hermes_on_desktop_path" ]; then
  assert_fail "desktop fixture has no Hermes on PATH" "found $_hermes_on_desktop_path"
  finish_tests
fi
: >"$HARNESS_DESKTOP_LOG"

reset_desktop_log() { : >"$HARNESS_DESKTOP_LOG"; }

run_desktop_sh() { # <harness> <event> <text>
  printf '' | HOME="$TMPDIR_ROOT/home" PATH="$DESKTOP_BIN:/usr/bin:/bin" \
    bash "$NOTIFY" "$@" --json
}

run_desktop_ps1() { # <harness> <event> <text>
  printf '' | HOME="$TMPDIR_ROOT/home" PATH="$DESKTOP_BIN:/usr/bin:/bin" \
    pwsh -NoProfile -File "$NOTIFY_PS1" "$@" -Json
}

# Linux backend fixture: uname reports Linux, and notify-send records argv in
# its own log. PowerShell's platform check reads the host OS, so this fixture
# drives the shell twin on any developer machine.
LINUX_DESKTOP_BIN="$TMPDIR_ROOT/linux-desktop-bin"
HARNESS_LINUX_LOG="$TMPDIR_ROOT/linux-desktop.log"
export HARNESS_LINUX_LOG
mkdir -p "$LINUX_DESKTOP_BIN"
for _linux_tool in bash jq cat date dirname shasum sha256sum cut od tr sed wc mkdir mktemp mv; do
  _linux_tool_path="$(command -v "$_linux_tool")" || continue
  [ -n "$_linux_tool_path" ] && ln -s "$_linux_tool_path" "$LINUX_DESKTOP_BIN/$_linux_tool"
done
cp "$DESKTOP_BIN/notify-send" "$LINUX_DESKTOP_BIN/notify-send"
cat >"$LINUX_DESKTOP_BIN/uname" <<'UNAME_STUB'
#!/usr/bin/env bash
printf 'Linux\n'
UNAME_STUB
chmod +x "$LINUX_DESKTOP_BIN/uname"
: >"$HARNESS_LINUX_LOG"

run_linux_desktop_sh() { # <harness> <event> <text>
  printf '' | HARNESS_NOTIFY_LOG="$HARNESS_LINUX_LOG" HARNESS_DESKTOP_LOG="$HARNESS_LINUX_LOG" \
    HOME="$TMPDIR_ROOT/home" PATH="$LINUX_DESKTOP_BIN:/usr/bin:/bin" bash "$NOTIFY" "$@" --json
}

test_single_channel_delivery() {
  write_config '{"harness-notify":{"channels":["telegram"]}}'
  reset_log
  local rc=0
  run_notify "" pi "done" "turn finished" || rc=$?
  local log
  log="$(cat "$HARNESS_NOTIFY_LOG")"
  if [ "$rc" -eq 0 ] &&
    printf '%s' "$log" | grep -qF $'\037send\037--to\037telegram\037--subject\037[pi] finished' &&
    printf '%s' "$log" | grep -qF $'\037--quiet' &&
    printf '%s' "$log" | grep -qF $'BODY\037turn finished'; then
    assert_pass "single channel: correct target, subject and body"
  else
    assert_fail "single-channel" "rc=$rc log: $log"
  fi
}

test_channel_fan_out() {
  write_config '{"harness-notify":{"channels":["telegram","ntfy"]}}'
  reset_log
  run_notify "" opencode approval "permission requested" || true
  local count
  count="$(grep -c '^ARGV' "$HARNESS_NOTIFY_LOG")"
  if [ "$count" -eq 2 ] &&
    grep -q $'\037--to\037ntfy' "$HARNESS_NOTIFY_LOG"; then
    assert_pass "fan-out: one delivery per configured channel"
  else
    assert_fail "fan-out" "expected 2 deliveries, log: $(cat "$HARNESS_NOTIFY_LOG")"
  fi
}

test_disabled_config_sends_nothing() {
  write_config '{"harness-notify":{"enable":false,"channels":["telegram"]}}'
  reset_log
  local rc=0
  run_notify "" pi "done" "silent" || rc=$?
  if [ "$rc" -eq 0 ] && [ ! -s "$HARNESS_NOTIFY_LOG" ]; then
    assert_pass "harness-notify.enable=false suppresses delivery"
  else
    assert_fail "disabled" "rc=$rc log: $(cat "$HARNESS_NOTIFY_LOG")"
  fi
}

test_missing_config_uses_defaults() {
  rm -rf "$TMPDIR_ROOT/home/.local/state"
  reset_log
  local rc=0
  run_notify "" cursor "done" "no config file" || rc=$?
  local count
  count="$(grep -c '^ARGV' "$HARNESS_NOTIFY_LOG")"
  if [ "$rc" -eq 0 ] && [ "$count" -eq 3 ] &&
    grep -q $'\037--to\037telegram' "$HARNESS_NOTIFY_LOG" &&
    grep -q $'\037--to\037ntfy' "$HARNESS_NOTIFY_LOG" &&
    grep -q $'\037--to\037discord' "$HARNESS_NOTIFY_LOG"; then
    assert_pass "absent config file falls back to all three default channels"
  else
    assert_fail "defaults" "rc=$rc count=$count log: $(cat "$HARNESS_NOTIFY_LOG")"
  fi
}

test_ps1_missing_config_uses_defaults() {
  # The Windows twin resolves its config from $HOME the same way, so an
  # isolated HOME with no config file exercises its declared default channels.
  rm -rf "$TMPDIR_ROOT/home/.local/state"
  reset_log
  local rc=0
  HOME="$TMPDIR_ROOT/home" PATH="$TMPDIR_ROOT/bin:$PATH" \
    pwsh -NoProfile -File "$NOTIFY_PS1" pi "done" "no config file" >/dev/null || rc=$?
  local count
  count="$(grep -c '^ARGV' "$HARNESS_NOTIFY_LOG")"
  if [ "$rc" -eq 0 ] && [ "$count" -eq 3 ] &&
    grep -q $'\037--to\037telegram' "$HARNESS_NOTIFY_LOG" &&
    grep -q $'\037--to\037ntfy' "$HARNESS_NOTIFY_LOG" &&
    grep -q $'\037--to\037discord' "$HARNESS_NOTIFY_LOG"; then
    assert_pass "the PowerShell twin falls back to the same three default channels"
  else
    assert_fail "ps1-defaults" "rc=$rc count=$count log: $(cat "$HARNESS_NOTIFY_LOG")"
  fi
}

test_missing_arguments_is_non_fatal() {
  write_config '{"harness-notify":{"channels":["telegram"]}}'
  reset_log
  local rc=0
  printf '' | HOME="$TMPDIR_ROOT/home" PATH="$TMPDIR_ROOT/bin:$PATH" \
    bash "$NOTIFY" pi 2>/dev/null || rc=$?
  if [ "$rc" -eq 0 ] && [ ! -s "$HARNESS_NOTIFY_LOG" ]; then
    assert_pass "missing arguments exit 0 (a hook must never fail the harness)"
  else
    assert_fail "usage" "rc=$rc log: $(cat "$HARNESS_NOTIFY_LOG")"
  fi
}

test_unknown_event_is_ignored() {
  write_config '{"harness-notify":{"channels":["telegram"]}}'
  reset_log
  local rc=0
  run_notify "" pi bogus "x" || rc=$?
  if [ "$rc" -eq 0 ] && [ ! -s "$HARNESS_NOTIFY_LOG" ]; then
    assert_pass "unknown event exits 0 without delivering"
  else
    assert_fail "unknown-event" "rc=$rc log: $(cat "$HARNESS_NOTIFY_LOG")"
  fi
}

test_hook_json_stdin_extracts_message() {
  write_config '{"harness-notify":{"channels":["telegram"]}}'
  reset_log
  run_notify '{"message":"tool finished: bash"}' copilot "done" || true
  if grep -q $'BODY\037tool finished: bash' "$HARNESS_NOTIFY_LOG"; then
    assert_pass "hook JSON on stdin: message field becomes the body"
  else
    assert_fail "stdin-json" "log: $(cat "$HARNESS_NOTIFY_LOG")"
  fi
}

test_plain_text_stdin_is_body() {
  write_config '{"harness-notify":{"channels":["telegram"]}}'
  reset_log
  run_notify 'plain hook output' vscode needs-input || true
  if grep -q $'BODY\037plain hook output' "$HARNESS_NOTIFY_LOG" &&
    grep -q $'\037[[]vscode] needs input' "$HARNESS_NOTIFY_LOG"; then
    assert_pass "plain stdin text is delivered with the event label as subject"
  else
    assert_fail "stdin-plain" "log: $(cat "$HARNESS_NOTIFY_LOG")"
  fi
}

test_body_is_capped() {
  write_config '{"harness-notify":{"channels":["telegram"],"max-chars":10}}'
  reset_log
  local long_body
  long_body="$(printf 'x%.0s' $(seq 1 50))"
  run_notify "" pi "done" "$long_body" || true
  local body
  body="$(grep '^BODY' "$HARNESS_NOTIFY_LOG" | cut -d$'\037' -f2)"
  if [ "${#body}" -eq 10 ]; then
    assert_pass "body is truncated to harness-notify.max-chars"
  else
    assert_fail "cap" "expected 10 chars, got ${#body}: $body"
  fi
}

test_desktop_events_without_hermes() {
  write_config '{"harness-notify":{"channels":["desktop"]}}'
  local event label
  for event in needs-input approval 'done'; do
    case "$event" in
    needs-input) label='needs input' ;;
    approval) label='approval needed' ;;
    done) label='finished' ;;
    esac
    reset_desktop_log
    reset_log
    local rc=0 out=""
    out="$(run_desktop_sh pi "$event" "body for $event" 2>"$TMPDIR_ROOT/desktop-err")" || rc=$?
    if [ "$rc" -eq 0 ] && case "$out" in *'osascript noise'*) false ;; *) true ;; esac &&
      jq -eM --arg event "$event" --arg text "body for $event" \
        '.version == 1 and .harness == "pi" and .event == $event and
       .status == "delivered" and .channels == ["desktop"] and
       .delivered == ["desktop"] and .failed == [] and .message == $text' \
        <<<"$out" >/dev/null &&
      grep -qF $'\037[pi] ' "$HARNESS_DESKTOP_LOG" &&
      grep -qF " $label"$'\037' "$HARNESS_DESKTOP_LOG" &&
      grep -qF $'\037body for '"$event" "$HARNESS_DESKTOP_LOG" &&
      [ ! -s "$HARNESS_NOTIFY_LOG" ]; then
      assert_pass "desktop $event emits the typed document without Hermes"
    else
      assert_fail "desktop-$event" "rc=$rc out=$out err=$(cat "$TMPDIR_ROOT/desktop-err") desktop=$(cat "$HARNESS_DESKTOP_LOG") hermes=$(cat "$HARNESS_NOTIFY_LOG")"
    fi
  done
}

test_desktop_error_event_kept() {
  write_config '{"harness-notify":{"channels":["desktop"]}}'
  reset_desktop_log
  local rc=0 out=""
  out="$(run_desktop_sh pi error 'legacy body' 2>"$TMPDIR_ROOT/desktop-err")" || rc=$?
  if [ "$rc" -eq 0 ] && jq -eM \
    '.event == "error" and .status == "delivered" and .message == "legacy body"' \
    <<<"$out" >/dev/null &&
    grep -qF $'\037[pi] error\037' "$HARNESS_DESKTOP_LOG"; then
    assert_pass "the pre-existing error event still reaches desktop delivery"
  else
    assert_fail "desktop-error" "rc=$rc out=$out desktop=$(cat "$HARNESS_DESKTOP_LOG")"
  fi
}

test_json_parity_sh_and_ps1() {
  write_config '{"harness-notify":{"channels":["desktop","telegram"],"max-chars":12}}'
  reset_desktop_log
  reset_log
  local sh_out="" ps_out="" sh_rc=0 ps_rc=0
  sh_out="$(HOME="$TMPDIR_ROOT/home" PATH="$TMPDIR_ROOT/bin:$DESKTOP_BIN:/usr/bin:/bin" \
    bash "$NOTIFY" opencode needs-input 'a body longer than the cap' --json \
    2>"$TMPDIR_ROOT/parity-sh-err")" || sh_rc=$?
  ps_out="$(HOME="$TMPDIR_ROOT/home" PATH="$TMPDIR_ROOT/bin:$DESKTOP_BIN:/usr/bin:/bin" \
    pwsh -NoProfile -File "$NOTIFY_PS1" opencode needs-input 'a body longer than the cap' -Json \
    2>"$TMPDIR_ROOT/parity-ps-err")" || ps_rc=$?
  printf '%s' "$sh_out" >"$TMPDIR_ROOT/parity-sh.json"
  printf '%s' "$ps_out" >"$TMPDIR_ROOT/parity-ps.json"
  if [ "$sh_rc" -eq 0 ] && [ "$ps_rc" -eq 0 ] &&
    cmp -s "$TMPDIR_ROOT/parity-sh.json" "$TMPDIR_ROOT/parity-ps.json" &&
    jq -eM '.message == "a body longe" and .delivered == ["desktop", "telegram"]' \
      <"$TMPDIR_ROOT/parity-sh.json" >/dev/null; then
    assert_pass "shell and PowerShell print the same JSON document"
  else
    assert_fail "json-parity" "sh_rc=$sh_rc ps_rc=$ps_rc sh=$sh_out ps=$ps_out sh_bytes=$(od -An -tx1 "$TMPDIR_ROOT/parity-sh.json") ps_bytes=$(od -An -tx1 "$TMPDIR_ROOT/parity-ps.json") sh_err=$(cat "$TMPDIR_ROOT/parity-sh-err") ps_err=$(cat "$TMPDIR_ROOT/parity-ps-err")"
  fi
}

test_json_parity_across_statuses() {
  local config sh_out ps_out sh_rc ps_rc expected
  for config in \
    '{"harness-notify":{"enable":false,"channels":["desktop"]}}|disabled|done' \
    '{"harness-notify":{"channels":["telegram"]}}|dropped|done' \
    '{"harness-notify":{"channels":["desktop"]}}|invalid|bogus'; do
    write_config "${config%%|*}"
    expected="$(printf '%s' "$config" | cut -d'|' -f2)"
    local event
    event="$(printf '%s' "$config" | cut -d'|' -f3)"
    sh_rc=0
    ps_rc=0
    sh_out="$(run_desktop_sh pi "$event" 'status body' 2>"$TMPDIR_ROOT/status-sh-err")" || sh_rc=$?
    ps_out="$(run_desktop_ps1 pi "$event" 'status body' 2>"$TMPDIR_ROOT/status-ps-err")" || ps_rc=$?
    if [ "$sh_rc" -eq 0 ] && [ "$ps_rc" -eq 0 ] && [ "$sh_out" = "$ps_out" ] &&
      jq -eM --arg status "$expected" '.status == $status' <<<"$sh_out" >/dev/null; then
      assert_pass "shell and PowerShell agree on the $expected document"
    else
      assert_fail "status-parity-$expected" "sh_rc=$sh_rc ps_rc=$ps_rc sh=$sh_out ps=$ps_out sh_err=$(cat "$TMPDIR_ROOT/status-sh-err") ps_err=$(cat "$TMPDIR_ROOT/status-ps-err")"
    fi
  done
}

test_ps1_desktop_never_invokes_hermes() {
  write_config '{"harness-notify":{"channels":["desktop"]}}'
  reset_desktop_log
  reset_log
  local rc=0 out=""
  out="$(run_desktop_ps1 cursor approval 'powershell body' 2>"$TMPDIR_ROOT/desktop-ps-err")" || rc=$?
  if [ "$rc" -eq 0 ] && jq -eM \
    '.event == "approval" and .status == "delivered" and .delivered == ["desktop"]' \
    <<<"$out" >/dev/null &&
    grep -qF $'\037[cursor] approval needed\037' "$HARNESS_DESKTOP_LOG" &&
    [ ! -s "$HARNESS_NOTIFY_LOG" ]; then
    assert_pass "the PowerShell twin delivers desktop notifications without Hermes"
  else
    assert_fail "ps1-desktop" "rc=$rc out=$out desktop=$(cat "$HARNESS_DESKTOP_LOG") hermes=$(cat "$HARNESS_NOTIFY_LOG") err=$(cat "$TMPDIR_ROOT/desktop-ps-err")"
  fi
}

test_malformed_config_json_parity() {
  # A malformed config must produce the same typed document on both twins.
  write_config '{not json'
  local sh_out="" ps_out="" sh_rc=0 ps_rc=0
  sh_out="$(printf '' | HOME="$TMPDIR_ROOT/home" PATH="$TMPDIR_ROOT/bin:$PATH" \
    bash "$NOTIFY" pi 'done' 'malformed config body' --json \
    2>"$TMPDIR_ROOT/malformed-sh-err")" || sh_rc=$?
  ps_out="$(printf '' | HOME="$TMPDIR_ROOT/home" PATH="$TMPDIR_ROOT/bin:$PATH" \
    pwsh -NoProfile -File "$NOTIFY_PS1" pi 'done' 'malformed config body' -Json \
    2>"$TMPDIR_ROOT/malformed-ps-err")" || ps_rc=$?
  printf '%s' "$sh_out" >"$TMPDIR_ROOT/malformed-sh.json"
  printf '%s' "$ps_out" >"$TMPDIR_ROOT/malformed-ps.json"
  if [ "$sh_rc" -eq 0 ] && [ "$ps_rc" -eq 0 ] &&
    cmp -s "$TMPDIR_ROOT/malformed-sh.json" "$TMPDIR_ROOT/malformed-ps.json" &&
    jq -eM '.status == "invalid" and .channels == [] and .delivered == [] and
      .failed == [] and .message == "malformed config body"' \
      <"$TMPDIR_ROOT/malformed-sh.json" >/dev/null; then
    assert_pass "malformed config: both twins emit the same invalid document"
  else
    assert_fail "malformed-config-parity" "sh_rc=$sh_rc ps_rc=$ps_rc sh=$sh_out ps=$ps_out sh_err=$(cat "$TMPDIR_ROOT/malformed-sh-err") ps_err=$(cat "$TMPDIR_ROOT/malformed-ps-err")"
  fi
}

test_unreadable_config_emits_invalid_document() {
  # An unreadable config takes the same invalid exit as malformed JSON, so an
  # explicit --json hook still receives a document instead of empty stdout.
  write_config '{"harness-notify":{"channels":["telegram"]}}'
  reset_log
  chmod 000 "$TMPDIR_ROOT/home/.local/state/nucleus/config.json"
  local out="" rc=0
  out="$(printf '' | HOME="$TMPDIR_ROOT/home" PATH="$TMPDIR_ROOT/bin:$PATH" \
    bash "$NOTIFY" pi 'done' 'unreadable config body' --json \
    2>"$TMPDIR_ROOT/unreadable-json-err")" || rc=$?
  chmod 600 "$TMPDIR_ROOT/home/.local/state/nucleus/config.json"
  if [ "$rc" -eq 0 ] && [ ! -s "$HARNESS_NOTIFY_LOG" ] &&
    jq -eM '.status == "invalid" and .message == "unreadable config body"' \
      <<<"$out" >/dev/null; then
    assert_pass "unreadable config emits an invalid document under --json"
  else
    assert_fail "unreadable-config-json" "rc=$rc out=$out err=$(cat "$TMPDIR_ROOT/unreadable-json-err")"
  fi
}

test_channels_null_parity() {
  # `channels: null` is an empty channel list, not a channel named "".
  write_config '{"harness-notify":{"channels":null}}'
  local sh_out="" ps_out="" sh_rc=0 ps_rc=0
  sh_out="$(run_desktop_sh pi 'done' 'null channels body' \
    2>"$TMPDIR_ROOT/null-channels-sh-err")" || sh_rc=$?
  ps_out="$(run_desktop_ps1 pi 'done' 'null channels body' \
    2>"$TMPDIR_ROOT/null-channels-ps-err")" || ps_rc=$?
  if [ "$sh_rc" -eq 0 ] && [ "$ps_rc" -eq 0 ] && [ "$sh_out" = "$ps_out" ] &&
    jq -eM '.status == "dropped" and .channels == [] and .delivered == []' \
      <<<"$sh_out" >/dev/null; then
    assert_pass "channels null: both twins emit an empty channels array"
  else
    assert_fail "channels-null-parity" "sh_rc=$sh_rc ps_rc=$ps_rc sh=$sh_out ps=$ps_out sh_err=$(cat "$TMPDIR_ROOT/null-channels-sh-err") ps_err=$(cat "$TMPDIR_ROOT/null-channels-ps-err")"
  fi
}

test_channels_empty_entries_parity() {
  # Empty and null entries are not targets; only real channels are emitted.
  write_config '{"harness-notify":{"channels":["","telegram",null]}}'
  reset_log
  local sh_out="" ps_out="" sh_rc=0 ps_rc=0
  sh_out="$(printf '' | HOME="$TMPDIR_ROOT/home" PATH="$TMPDIR_ROOT/bin:$PATH" \
    bash "$NOTIFY" pi 'done' 'empty channels body' --json \
    2>"$TMPDIR_ROOT/empty-channels-sh-err")" || sh_rc=$?
  ps_out="$(printf '' | HOME="$TMPDIR_ROOT/home" PATH="$TMPDIR_ROOT/bin:$PATH" \
    pwsh -NoProfile -File "$NOTIFY_PS1" pi 'done' 'empty channels body' -Json \
    2>"$TMPDIR_ROOT/empty-channels-ps-err")" || ps_rc=$?
  if [ "$sh_rc" -eq 0 ] && [ "$ps_rc" -eq 0 ] && [ "$sh_out" = "$ps_out" ] &&
    jq -eM '.channels == ["telegram"] and .delivered == ["telegram"]' \
      <<<"$sh_out" >/dev/null; then
    assert_pass "empty channel entries: both twins normalize to real targets"
  else
    assert_fail "empty-channels-parity" "sh_rc=$sh_rc ps_rc=$ps_rc sh=$sh_out ps=$ps_out sh_err=$(cat "$TMPDIR_ROOT/empty-channels-sh-err") ps_err=$(cat "$TMPDIR_ROOT/empty-channels-ps-err")"
  fi
}

test_desktop_only_failure_has_no_hermes_warning() {
  # A desktop-only failure must not claim Hermes was missing: no Hermes target
  # was configured, so neither twin should print that diagnostic.
  write_config '{"harness-notify":{"channels":["desktop"]}}'
  reset_desktop_log
  reset_log
  local sh_out="" ps_out="" sh_err="" ps_err="" sh_rc=0 ps_rc=0
  local sh_warning=no ps_warning=no
  sh_out="$(printf '' | HARNESS_NOTIFY_DESKTOP_FAIL=1 HOME="$TMPDIR_ROOT/home" \
    PATH="$DESKTOP_BIN:/usr/bin:/bin" bash "$NOTIFY" pi 'done' 'desktop failure body' --json \
    2>"$TMPDIR_ROOT/desktop-fail-sh-err")" || sh_rc=$?
  ps_out="$(printf '' | HARNESS_NOTIFY_DESKTOP_FAIL=1 HOME="$TMPDIR_ROOT/home" \
    PATH="$DESKTOP_BIN:/usr/bin:/bin" pwsh -NoProfile -File "$NOTIFY_PS1" \
    pi 'done' 'desktop failure body' -Json \
    2>"$TMPDIR_ROOT/desktop-fail-ps-err")" || ps_rc=$?
  sh_err="$(cat "$TMPDIR_ROOT/desktop-fail-sh-err")"
  ps_err="$(cat "$TMPDIR_ROOT/desktop-fail-ps-err")"
  case "$sh_err" in *'hermes is not on PATH'*) sh_warning=yes ;; esac
  case "$ps_err" in *'hermes is not on PATH'*) ps_warning=yes ;; esac
  if [ "$sh_rc" -eq 0 ] && [ "$ps_rc" -eq 0 ] && [ "$sh_out" = "$ps_out" ] &&
    [ "$sh_warning" = no ] && [ "$ps_warning" = no ] &&
    [ ! -s "$HARNESS_NOTIFY_LOG" ] &&
    jq -eM '.status == "dropped" and .delivered == [] and .failed == ["desktop"]' \
      <<<"$sh_out" >/dev/null; then
    assert_pass "desktop-only failure: neither twin warns about missing Hermes"
  else
    assert_fail "desktop-only-hermes-warning" "sh_rc=$sh_rc ps_rc=$ps_rc sh_warning=$sh_warning ps_warning=$ps_warning sh=$sh_out ps=$ps_out sh_err=$sh_err ps_err=$ps_err"
  fi
}

test_linux_desktop_backend_uses_notify_send() {
  write_config '{"harness-notify":{"channels":["desktop"]}}'
  : >"$HARNESS_LINUX_LOG"
  local rc=0 out=""
  out="$(run_linux_desktop_sh pi 'done' 'linux body' 2>"$TMPDIR_ROOT/linux-err")" || rc=$?
  if [ "$rc" -eq 0 ] && jq -eM \
    '.event == "done" and .status == "delivered" and .channels == ["desktop"] and
     .delivered == ["desktop"] and .message == "linux body"' \
    <<<"$out" >/dev/null &&
    grep -qF $'\037[pi] finished\037linux body' "$HARNESS_LINUX_LOG"; then
    assert_pass "the Linux desktop backend delivers through notify-send"
  else
    assert_fail "the Linux desktop backend delivers through notify-send" \
      "rc=$rc out=$out log=$(cat "$HARNESS_LINUX_LOG") err=$(cat "$TMPDIR_ROOT/linux-err")"
  fi
}

test_bootstrap_provisions_libnotify_for_linux_only() {
  local _flake="$SCRIPT_DIR/../../src/flake.nix"
  local _env="$SCRIPT_DIR/../../scripts/bootstrap-versions.env"
  local _mac _linux _provision
  local _scope=no _linux_derived=no _mac_derived=no _mac_literal=no
  _mac="$(mktemp)"
  _linux="$(mktemp)"
  sed -n '/bootstrap-deps = pkgsMac.symlinkJoin/,/};/p' "$_flake" >"$_mac"
  sed -n '/bootstrap-deps = pkgsLinux.symlinkJoin/,/};/p' "$_flake" >"$_linux"
  _provision="$(awk -v start='# --- PROVISION: always installed -------------------------------------------' '
    $0 == start { inside = 1; next }
    /^# ---/ { inside = 0 }
    inside { print }
  ' "$_env")"
  if printf '%s\n' "$_provision" | grep -qFx 'NUCLEUS_LIBNOTIFY_SCOPE=linux'; then _scope=yes; fi
  if grep -qF 'bootstrapToolsForPlatform "provision" "linux"' "$_linux"; then _linux_derived=yes; fi
  if grep -qF 'bootstrapToolsForPlatform "provision" "darwin"' "$_mac"; then _mac_derived=yes; fi
  if grep -qF 'libnotify' "$_mac"; then _mac_literal=yes; fi
  if [ "$_scope" = yes ] && [ "$_linux_derived" = yes ] &&
    [ "$_mac_derived" = yes ] && [ "$_mac_literal" = no ]; then
    assert_pass "bootstrap provisions libnotify on Linux and not on macOS"
  else
    assert_fail "bootstrap provisions libnotify on Linux and not on macOS" \
      "scope=$_scope linux=$_linux_derived mac=$_mac_derived mac_literal=$_mac_literal"
  fi
  rm -f "$_mac" "$_linux"
}

test_missing_hermes_is_non_fatal() {
  write_config '{"harness-notify":{"channels":["telegram"]}}'
  reset_log
  local compatible_bash=""
  local rc=0
  # Resolve a bash >= 5.1 from the full test environment before restricting PATH,
  # so the hook exercises the missing-hermes path rather than the bash guard.
  # shellcheck disable=SC2016 # reason: BASH_VERSINFO must expand inside the invoked bash, not the outer shell
  if [ -n "${BASH-}" ] && [ -x "${BASH}" ] &&
    "${BASH}" -c 'exit $(( BASH_VERSINFO[0] > 5 || (BASH_VERSINFO[0] == 5 && BASH_VERSINFO[1] >= 1) ? 0 : 1 ))' 2>/dev/null; then
    compatible_bash="$BASH"
  else
    compatible_bash="$(command -v bash 2>/dev/null || true)"
  fi
  # shellcheck disable=SC2016 # reason: BASH_VERSINFO must expand inside the invoked bash, not the outer shell
  if [ -z "$compatible_bash" ] || [ ! -x "$compatible_bash" ] ||
    ! "$compatible_bash" -c 'exit $(( BASH_VERSINFO[0] > 5 || (BASH_VERSINFO[0] == 5 && BASH_VERSINFO[1] >= 1) ? 0 : 1 ))' 2>/dev/null; then
    assert_fail "missing-hermes" "no compatible bash (>= 5.1) available in the test environment"
    return
  fi
  # PATH deliberately excludes the stub directory.
  printf '' | HOME="$TMPDIR_ROOT/home" PATH="/usr/bin:/bin" \
    "$compatible_bash" "$NOTIFY" pi "done" "no hermes" 2>/dev/null || rc=$?
  if [ "$rc" -eq 0 ] && [ ! -s "$HARNESS_NOTIFY_LOG" ]; then
    assert_pass "missing hermes exits 0 (hooks must never fail the harness)"
  else
    assert_fail "missing-hermes" "rc=$rc log: $(cat "$HARNESS_NOTIFY_LOG")"
  fi
}

test_unreadable_config_is_non_fatal() {
  # An unreadable config must take the unparsable exit rather than dying under
  # `set -e`: the hook's own failure would reach the harness as an error.
  write_config '{"harness-notify":{"channels":["telegram"]}}'
  reset_log
  chmod 000 "$TMPDIR_ROOT/home/.local/state/nucleus/config.json"
  local rc=0
  local err=""
  err="$(run_notify "" pi "done" "unreadable config" 2>&1 >/dev/null)" || rc=$?
  chmod 600 "$TMPDIR_ROOT/home/.local/state/nucleus/config.json"
  local warned=no
  case "$err" in *"could not parse nucleus config"*) warned=yes ;; esac
  if [ "$rc" -eq 0 ] && [ ! -s "$HARNESS_NOTIFY_LOG" ] && [ "$warned" = yes ]; then
    assert_pass "an unreadable config warns and sends nothing instead of dying"
  else
    assert_fail "unreadable-config" "rc=$rc warned=$warned log: $(cat "$HARNESS_NOTIFY_LOG")"
  fi
}

test_desktop_events_without_hermes
test_linux_desktop_backend_uses_notify_send
test_bootstrap_provisions_libnotify_for_linux_only
test_desktop_error_event_kept
test_json_parity_sh_and_ps1
test_json_parity_across_statuses
test_malformed_config_json_parity
test_unreadable_config_emits_invalid_document
test_channels_null_parity
test_channels_empty_entries_parity
test_desktop_only_failure_has_no_hermes_warning
test_ps1_desktop_never_invokes_hermes
test_single_channel_delivery
test_channel_fan_out
test_disabled_config_sends_nothing
test_missing_config_uses_defaults
test_ps1_missing_config_uses_defaults
test_unreadable_config_is_non_fatal
test_missing_arguments_is_non_fatal
test_unknown_event_is_ignored
test_hook_json_stdin_extracts_message
test_plain_text_stdin_is_body
test_body_is_capped
test_missing_hermes_is_non_fatal

finish_tests
