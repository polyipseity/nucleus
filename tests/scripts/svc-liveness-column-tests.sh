#!/usr/bin/env bash
# The liveness column of `nucleus svc list` and `status`: a service whose
# declared endpoint refuses the connection is dead, a service with no declared
# endpoint is '-', and the column never claims a verdict it did not probe. The
# probe itself (live, unknown, timeout) is asserted in
# tests/nucleus_svc/test_probes.py, next to the code that runs it.

set -euo pipefail

SCRIPT_DIR="$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd -P)"
REPO_ROOT="$(CDPATH='' cd -- "$SCRIPT_DIR/../.." && pwd -P)"
readonly SCRIPT_DIR REPO_ROOT
# shellcheck source=./test-lib.sh
. "$SCRIPT_DIR/test-lib.sh"

require_command jq "the liveness column is projected with jq"

SVC_SH="$REPO_ROOT/scripts/svc.sh"

_tmp="$(mktemp -d)"
trap 'rm -rf "$_tmp"' EXIT

mkdir -p "$_tmp/repo/src/modules" "$_tmp/bin" "$_tmp/home" "$_tmp/log"
: >"$_tmp/repo/src/flake.nix"
ln -sfn "$REPO_ROOT/src/scripts" "$_tmp/repo/src/scripts"

# 127.0.0.1:1 refuses every connection, so the probe answer is a confident dead
# without depending on a real service or on this host's registry.
cat >"$_tmp/repo/src/modules/services.json" <<JSON
{
  "\$logging": {
    "MacBook": {
      "logDir": "$_tmp/log",
      "systemLogDir": "$_tmp/syslog"
    }
  },
  "dead-endpoint": {
    "displayName": "Dead Endpoint",
    "network": {
      "default": {"host": "127.0.0.1", "port": 1, "protocol": "tcp"}
    },
    "hosts": {
      "MacBook": {
        "type": "macos-launchctl",
        "service": "local.dead-endpoint",
        "scope": "user",
        "launchdDomain": "gui"
      }
    }
  },
  "no-endpoint": {
    "displayName": "No Endpoint",
    "hosts": {
      "MacBook": {
        "type": "macos-launchctl",
        "service": "local.no-endpoint",
        "scope": "user",
        "launchdDomain": "gui"
      }
    }
  }
}
JSON

run_svc() { # <svc.sh args...>
  env NUCLEUS_HOST=MacBook \
    NUCLEUS_REPO_ROOT="$_tmp/repo" \
    HOME="$_tmp/home" \
    NUCLEUS_LOG_DIR="$_tmp/log" \
    bash "$SVC_SH" "$@"
}

section 1 "An endpoint that refuses the connection reports dead"

dead_json="$(run_svc status --json dead-endpoint)"
if printf '%s' "$dead_json" | jq -e '.services["dead-endpoint"].liveness == "dead"' >/dev/null; then
  assert_pass "a refused TCP connection reports liveness=dead"
else
  assert_fail "a refused TCP connection reports liveness=dead" "$dead_json"
fi

list_json="$(run_svc list --json)"
if printf '%s' "$list_json" | jq -e '.services["dead-endpoint"].liveness == "dead"' >/dev/null; then
  assert_pass "list reports the same dead verdict"
else
  assert_fail "list reports the same dead verdict" "$list_json"
fi

section 2 "A service with no declared endpoint reports a dash"

if printf '%s' "$list_json" | jq -e '.services["no-endpoint"].liveness == "-"' >/dev/null; then
  assert_pass "no declared endpoint reports liveness=-"
else
  assert_fail "no declared endpoint reports liveness=-" "$list_json"
fi

no_json="$(run_svc status --json no-endpoint)"
if printf '%s' "$no_json" | jq -e '.services["no-endpoint"].liveness == "-"' >/dev/null; then
  assert_pass "status does not probe a service with no endpoint"
else
  assert_fail "status does not probe a service with no endpoint" "$no_json"
fi

section 3 "The text listing carries the column and the JSON keys stay complete"

text="$(run_svc list)"
if printf '%s\n' "$text" | head -n 1 | grep -q 'Liveness'; then
  assert_pass "the text header names the liveness column"
else
  assert_fail "the text header names the liveness column" "$(printf '%s\n' "$text" | head -n 1)"
fi

if printf '%s' "$list_json" | jq -e '[.services[] |
  (.liveness | type == "string") and
  (.liveness == "live" or .liveness == "dead" or .liveness == "unknown" or .liveness == "-" or .liveness == "n/a")
] | all' >/dev/null; then
  assert_pass "every liveness value is one of the five documented verdicts"
else
  assert_fail "every liveness value is one of the five documented verdicts" "$list_json"
fi

finish_tests
