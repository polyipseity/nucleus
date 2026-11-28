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
test_desktop_error_event_kept
test_json_parity_sh_and_ps1
test_json_parity_across_statuses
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
