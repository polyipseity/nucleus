#!/usr/bin/env bash
# Tests for live instance enumeration in src/scripts/lib/svc-instances.sh:
# literal prefix matching against the platform manager, and the empty results
# callers treat as "no instance".

set -euo pipefail

SCRIPT_DIR="$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd -P)"
REPO_ROOT="$(CDPATH='' cd -- "$SCRIPT_DIR/../.." && pwd -P)"
readonly SCRIPT_DIR REPO_ROOT
# shellcheck source=./test-lib.sh
. "$SCRIPT_DIR/test-lib.sh"

ensure_safe_rm_env
# shellcheck source=../../src/scripts/lib/svc-instances.sh
. "$REPO_ROOT/src/scripts/lib/svc-instances.sh"

require_command jq "svc-instances tests parse registry JSON with jq"

_tmp="$(mktemp -d)"
trap 'rm -rf "$_tmp"' EXIT
mkdir -p "$_tmp/bin"

# --- Fake service managers ---------------------------------------------------
# The library enumerates live instances through the platform manager, so the
# fakes emit fixed lists: assertions then describe the enumeration contract, not
# whatever happens to be running on the test machine.
cat >"$_tmp/bin/launchctl" <<'FAKE_LAUNCHCTL'
#!/usr/bin/env bash
[ "${1:-}" = "list" ] || exit 1
printf 'PID\tStatus\tLabel\n'
for _label in ${FAKE_LIVE:-}; do printf '4242\t0\t%s\n' "$_label"; done
FAKE_LAUNCHCTL
cat >"$_tmp/bin/systemctl" <<'FAKE_SYSTEMCTL'
#!/usr/bin/env bash
for _arg in "$@"; do
  if [ "$_arg" = "list-units" ]; then
    for _unit in ${FAKE_UNITS:-}; do printf '%s loaded active running fake\n' "$_unit"; done
    exit 0
  fi
done
exit 1
FAKE_SYSTEMCTL
chmod +x "$_tmp/bin/launchctl" "$_tmp/bin/systemctl"
PATH="$_tmp/bin:$PATH"
export PATH
FAKE_LIVE=""
FAKE_UNITS=""
export FAKE_LIVE FAKE_UNITS

LAUNCHCTL_ENTRY='{"type": "macos-launchctl","service":"local.cloud-mount.","scope":"user","launchdDomain":"gui","prefixMatch":true}'
SYSTEMCTL_ENTRY='{"type": "nixos-systemctl","service":"cloud-mount-","scope":"user","prefixMatch":true}'

# assert_eq: Compare an actual value with the expected one.
assert_eq() { # <test name> <expected> <actual>
  if [ "$2" = "$3" ]; then
    assert_pass "$1"
  else
    assert_fail "$1" "expected '$2', got '$3'"
  fi
}

section 1 "Live enumeration"
FAKE_LIVE="local.cloud-mount.a xlocal.cloud-mount.b local.cloud-mount.c unrelated"
export FAKE_LIVE
assert_eq "launchctl instances match the literal prefix only" "local.cloud-mount.a
local.cloud-mount.c" "$(svc_prefix_instances "$LAUNCHCTL_ENTRY")"

FAKE_LIVE=""
export FAKE_LIVE
assert_eq "no live instance yields empty output" "" "$(svc_prefix_instances "$LAUNCHCTL_ENTRY")"
if svc_prefix_instances "$LAUNCHCTL_ENTRY" >/dev/null; then
  assert_pass "no live instance still exits 0"
else
  assert_fail "no live instance still exits 0" "enumeration failed on an empty result"
fi

FAKE_UNITS="cloud-mount-b.service xcloud-mount-c.service"
export FAKE_UNITS
assert_eq "systemd units match the literal prefix only" "cloud-mount-b.service" \
  "$(svc_prefix_instances "$SYSTEMCTL_ENTRY")"
FAKE_UNITS=""
export FAKE_UNITS

# WHY: without the guard, awk's index(s, "") matches every row, so a prefix-less
# entry would enumerate everything the manager knows.
FAKE_LIVE="local.other local.unrelated"
export FAKE_LIVE
assert_eq "an entry with no service prefix enumerates nothing" "" \
  "$(svc_prefix_instances '{"type": "macos-launchctl","scope":"user"}')"
FAKE_LIVE=""
export FAKE_LIVE

finish_tests
