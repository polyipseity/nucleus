#!/usr/bin/env bash
# Tests for launchctl_service_enabled in
# src/scripts/lib/macos-launch-services.sh: the disabled gate that
# `launchctl enable` and `launchctl disable` write. `launchctl list` shows
# loaded-ness, so a status derived from it cannot see the gate at all, which is
# why `nucleus-svc enable` and `disable` looked inert. The assertions describe
# the contract: two exact override lines are read and every other shape,
# including a failed command, is unknown. The tri-state status projection that
# consumes this verdict is asserted in tests/nucleus_svc/test_actions.py.

set -euo pipefail

SCRIPT_DIR="$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd -P)"
readonly SCRIPT_DIR
# shellcheck source=./test-lib.sh
. "$SCRIPT_DIR/test-lib.sh"

ensure_safe_rm_env
init_test_state
# shellcheck source=../../src/scripts/lib/macos-launch-services.sh
. "$SCRIPT_DIR/../../src/scripts/lib/macos-launch-services.sh"
# svc_status ends with the shared health-marker epilogue, so the suite sources it
# instead of shadowing it.
# shellcheck source=../../src/scripts/lib/service-health.sh
. "$SCRIPT_DIR/../../src/scripts/lib/service-health.sh"

require_command jq "the status projection reads the JSON svc_status emits"

# svc_status runs as root against the console user's session; the suite is not
# root, but the name stays defined so the branch cannot trip `set -u`.
# shellcheck disable=SC2034 # reason: read by the extracted svc_status body, not by this file
REAL_USER_UID="$(id -u)"

_tmp="$(mktemp -d)"
trap 'rm -rf "$_tmp"' EXIT
mkdir -p "$_tmp/bin"

FAKE_LOG="$_tmp/launchctl.log"
FAKE_BODY="$_tmp/print-disabled.body"
FAKE_RC="$_tmp/print-disabled.rc"
# FAKE_LOADED: the labels the fake reports as loaded, so the status assertions
# can tell a running job from an unloaded one.
FAKE_LOADED=""
FAKE_SUDO_RC="0"
FAKE_PRINT_INCONCLUSIVE_WITHOUT_SUDO="0"
export FAKE_LOG FAKE_BODY FAKE_RC FAKE_LOADED FAKE_SUDO_RC FAKE_PRINT_INCONCLUSIVE_WITHOUT_SUDO

# --- Fake service manager -----------------------------------------------------
# Models only what the code under test reads: a print-disabled reply and its exit
# status from files, so a well-formed reply and a broken read are both reachable,
# plus list and print for the loaded-ness svc_status still derives from them. The
# sudo stub logs and executes, which is how the sudo prefix a system-scope probe
# passes stays observable.
cat >"$_tmp/bin/launchctl" <<'FAKE_LAUNCHCTL'
#!/usr/bin/env bash
printf '%s\n' "$*" >>"$FAKE_LOG"
case "${1:-}" in
print-disabled)
  if [ "${FAKE_PRINT_INCONCLUSIVE_WITHOUT_SUDO:-0}" = "1" ] && [ "${FAKE_SUDO_ACTIVE:-0}" != "1" ]; then
    printf '\n' >&2
    exit 150
  fi
  cat "$FAKE_BODY"
  exit "$(cat "$FAKE_RC")"
  ;;
list)
  printf 'PID\tStatus\tLabel\n'
  for _label in ${FAKE_LOADED:-}; do printf '4242\t0\t%s\n' "$_label"; done
  ;;
print)
  if [ "${FAKE_PRINT_INCONCLUSIVE_WITHOUT_SUDO:-0}" = "1" ] && [ "${FAKE_SUDO_ACTIVE:-0}" != "1" ]; then
    printf 'Not privileged\n' >&2
    exit 150
  fi
  for _label in ${FAKE_LOADED:-}; do
    case "${*: -1}" in
    */"$_label")
      printf 'state = running\n\tpid = 4242\n'
      exit 0
      ;;
    esac
  done
  printf 'Could not find service\n' >&2
  exit 113
  ;;
esac
exit 0
FAKE_LAUNCHCTL
cat >"$_tmp/bin/sudo" <<'FAKE_SUDO'
#!/usr/bin/env bash
printf 'sudo %s\n' "$*" >>"$FAKE_LOG"
if [ "${FAKE_SUDO_RC:-0}" != "0" ]; then exit "$FAKE_SUDO_RC"; fi
if [ "${1:-}" = "-n" ]; then shift; fi
export FAKE_SUDO_ACTIVE=1
exec "$@"
FAKE_SUDO
chmod +x "$_tmp/bin/launchctl" "$_tmp/bin/sudo"
PATH="$_tmp/bin:$PATH"
export PATH

_DOMAIN="gui/501"

# assert_eq <expected> <actual> <test name>: the shape the plan's test cases use.
assert_eq() { # <expected> <actual> <name>
  if [ "$1" = "$2" ]; then
    assert_pass "$3"
  else
    assert_fail "$3" "expected '$1', got '$2'"
  fi
}

# contains <haystack> <needle>
contains() {
  case "$1" in
  *"$2"*) return 0 ;;
  *) return 1 ;;
  esac
}

# override_map <entry...>: the reply shape `launchctl print-disabled` emits, one
# `"<label>" => enabled|disabled` line per overridden label, including the blank
# lead line and the tab indentation of the real command.
override_map() { # <entry...>
  local out=$'\n\tdisabled services = {\n' entry
  for entry in "$@"; do
    out+="$(printf '\t\t%s\n' "$entry")"
  done
  printf '%s\t}\n' "$out"
}

# serve <exit status> [entry...]: a fresh reply and an empty call log.
serve() { # <rc> [entry...]
  local rc="$1"
  shift
  if [ "$#" -gt 0 ]; then
    override_map "$@" >"$FAKE_BODY"
  else
    : >"$FAKE_BODY"
  fi
  printf '%s\n' "$rc" >"$FAKE_RC"
  : >"$FAKE_LOG"
  FAKE_SUDO_RC="0"
  FAKE_PRINT_INCONCLUSIVE_WITHOUT_SUDO="0"
  export FAKE_SUDO_RC FAKE_PRINT_INCONCLUSIVE_WITHOUT_SUDO
}

# probe_rc <domain-target> <label> <sudo-prefix>: "rc=<status> out=<verdict>", so
# the always-zero return contract is asserted alongside each verdict.
probe_rc() { # <domain-target> <label> <sudo-prefix>
  local _out _rc=0
  _out=$(launchctl_service_enabled "$@") || _rc=$?
  printf 'rc=%s out=%s' "$_rc" "$_out"
}

section 1 "Verdict from the overrides database"

serve 0 '"local.demo" => disabled' '"local.other" => enabled'
assert_eq "disabled" "$(launchctl_service_enabled "$_DOMAIN" local.demo '')" \
  "a label the overrides database marks disabled reports disabled"

serve 0 '"local.demo" => enabled' '"local.other" => disabled'
assert_eq "enabled" "$(launchctl_service_enabled "$_DOMAIN" local.demo '')" \
  "a label the overrides database marks enabled reports enabled"

serve 0 '"local.other" => disabled' '"local.third" => enabled'
assert_eq "unknown" "$(launchctl_service_enabled "$_DOMAIN" local.absent '')" \
  "a label missing from the overrides database reports unknown, not enabled"

serve 0 '"local.demo-extra" => disabled'
assert_eq "unknown" "$(launchctl_service_enabled "$_DOMAIN" local.demo '')" \
  "a longer label that starts the same way is not a match"

serve 0 '"local.demo" => disabled'
assert_eq "rc=0 out=disabled" "$(probe_rc "$_DOMAIN" local.demo '')" \
  "a disabled verdict returns 0"

serve 0 '"local.demo" => enabled'
assert_eq "rc=0 out=enabled" "$(probe_rc "$_DOMAIN" local.demo '')" \
  "an enabled verdict returns 0"

serve 0 '"local.other" => enabled'
assert_eq "rc=0 out=unknown" "$(probe_rc "$_DOMAIN" local.demo '')" \
  "an unknown verdict returns 0"

section 2 "A read that cannot be trusted is unknown, never enabled"

serve 1 '"local.demo" => disabled'
assert_eq "unknown" "$(launchctl_service_enabled "$_DOMAIN" local.demo '')" \
  "a failing launchctl reports unknown even when its output claims disabled"

serve 2 '"local.demo" => enabled'
assert_eq "unknown" "$(launchctl_service_enabled "$_DOMAIN" local.demo '')" \
  "a failing launchctl reports unknown even when its output claims enabled"

serve 0
assert_eq "unknown" "$(launchctl_service_enabled "$_DOMAIN" local.demo '')" \
  "an empty reply reports unknown"

serve 0 'state = running' 'pid = 4242'
assert_eq "unknown" "$(launchctl_service_enabled "$_DOMAIN" local.demo '')" \
  "a reply without the overrides map reports unknown"

serve 0 'local.demo => disabled'
assert_eq "unknown" "$(launchctl_service_enabled "$_DOMAIN" local.demo '')" \
  "an unquoted line is not one of the two shapes the probe reads"

section 3 "The probe addresses the domain target with the caller's sudo prefix"

serve 0 '"local.demo" => enabled'
_rc=0
launchctl_service_enabled "$_DOMAIN" local.demo '' >/dev/null || _rc=$?
assert_eq "print-disabled gui/501" "$(cat "$FAKE_LOG")" \
  "a gui probe reads the gui domain target"
assert_eq "0" "$_rc" "a gui probe returns 0"

serve 0 '"local.demo" => enabled'
_rc=0
launchctl_service_enabled system local.demo sudo >/dev/null || _rc=$?
if [ "$_rc" -eq 0 ] && contains "$(cat "$FAKE_LOG")" "sudo launchctl print-disabled system"; then
  assert_pass "a system probe reads the system domain target through the sudo prefix"
else
  assert_fail "a system probe reads the system domain target through the sudo prefix" \
    "rc=$_rc log=[$(tr '\n' ';' <"$FAKE_LOG")]"
fi

finish_tests
