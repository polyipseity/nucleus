#!/usr/bin/env bash
# cloud-drives-units-tests.sh: contract of the generated NixOS mount units.
#
# The units delegate every per-mount value to the positional daemon CLI and
# delegate revival to systemd Restart=always, mirroring launchd KeepAlive on
# macOS. Every pin is static because rendering the units needs nixpkgs, which
# is unreachable offline here. The argv-whole guarantee moved with the mount
# loop to tests/nucleus_svc/test_daemons.py.
# shellcheck shell=bash
set -euo pipefail

SCRIPT_DIR="$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd -P)"
# shellcheck source=./test-lib.sh
. "$SCRIPT_DIR/test-lib.sh"

REPO_ROOT="$(CDPATH='' cd -- "$SCRIPT_DIR/../.." && pwd -P)"
NIX_FILE="$REPO_ROOT/src/modules/cloud-drives.nix"

section "1" "the mount unit supervises instead of delegating retry"

# The Service block of the cloud-mount unit: everything after its Description
# line up to the closing brace. The block contains no nested braces, so the
# first closing brace terminates it.
SERVICE_BLOCK="$(
  awk '
    /Description = "rclone cloud mount:/ { in_mount = 1 }
    in_mount && /Service = \{/ { in_service = 1 }
    in_service { print }
    in_service && /^ +};[[:space:]]*$/ { exit }
  ' "$NIX_FILE"
)"
if [ -n "$SERVICE_BLOCK" ]; then
  assert_pass "cloud-mount Service block extracted"
else
  assert_fail "cloud-mount Service block extracted" "no cloud-mount unit found in cloud-drives.nix"
fi

if printf '%s' "$SERVICE_BLOCK" | grep -q 'Restart = "always"'; then
  assert_pass "systemd owns revival with Restart=always"
else
  assert_fail "systemd owns revival with Restart=always" "no Restart = \"always\" in the unit"
fi

if printf '%s' "$SERVICE_BLOCK" | grep -q 'RestartSec = 30'; then
  assert_pass "restart backoff is 30 seconds"
else
  assert_fail "restart backoff is 30 seconds" "no RestartSec = 30 in the unit"
fi

# WHY the three facts and not one ordered regex: the assignment spans several
# lines once it is formatted, and grep matches per line, so an ordered pattern
# only passed while the expression happened to be a single line.
CLEAN_PRE="$(
  printf '%s\n' "$SERVICE_BLOCK" |
    awk '/ExecStartPre =/ { in_pre = 1 } in_pre { print } in_pre && /^ *\);/ { exit }'
)"
if printf '%s' "$CLEAN_PRE" | grep -q 'escapeShellArgs' &&
  printf '%s' "$CLEAN_PRE" | grep -q 'rcloneMount' &&
  printf '%s' "$CLEAN_PRE" | grep -q '"clean"'; then
  assert_pass "ExecStartPre runs the wrapper clean pass on the escaped mount point"
else
  assert_fail "ExecStartPre runs the wrapper clean pass on the escaped mount point" "the clean-mode ExecStartPre lost escapeShellArgs, rcloneMount, or its clean word"
fi

# Regression pin (Task 8 caught the wrapper being invoked without its mode
# word, which exits 2 on every launch): the shared argument list must start
# with the mount mode token before the instance id.
CLI_LIST="$(
  awk '/mkMountCliArgs =/ { in_fn = 1 } in_fn && /^    in$/ { in_list = 1; next } in_list { print; if (/mount.extraArgs;/) exit }' "$NIX_FILE"
)"
first_token="$(printf '%s\n' "$CLI_LIST" | sed -n '/^    \[$/{n;p;}' | head -n 1 | tr -d '[:space:]')"
if [ "$first_token" = '"mount"' ]; then
  assert_pass "argument list starts with the mount mode word"
else
  assert_fail "argument list starts with the mount mode word" "first token was ${first_token:-<none>}"
fi

# WHY two facts: same reason as the clean pass above, plus the call is now
# wrapped across lines by the formatter.
START_CMD="$(
  printf '%s\n' "$SERVICE_BLOCK" |
    awk '/ExecStart =/ { in_start = 1 } in_start { print } in_start && /^ *\);/ { exit }'
)"
if printf '%s' "$START_CMD" | grep -q 'escapeShellArgs' &&
  printf '%s' "$START_CMD" | grep -q 'mkMountCliArgs mount'; then
  assert_pass "ExecStart carries the shared positional CLI with escaped words"
else
  assert_fail "ExecStart carries the shared positional CLI with escaped words" "ExecStart does not escape mkMountCliArgs mount"
fi

# The mount loop is Python now, so the unit must name the package whose wrapper
# carries rclone on PATH rather than a retired shell payload.
if grep -q 'service-commands.nix' "$NIX_FILE" && grep -q 'commands.rcloneMount' "$NIX_FILE"; then
  assert_pass "the mount unit names the python rclone-mount daemon"
else
  assert_fail "the mount unit names the python rclone-mount daemon" "no nucleus-rclone-mount command in cloud-drives.nix"
fi

# Regression pin (Task 5 caught the POSIX rewrite silently dropping these):
# the base five rclone flags the pre-rewrite backends and the Windows catalog
# all inject must reach every mount on this host too.
if grep -q '++ baseMountArgs' "$NIX_FILE"; then
  assert_pass "mkMountCliArgs includes the base flag set"
else
  assert_fail "mkMountCliArgs includes the base flag set" "no ++ baseMountArgs in cloud-drives.nix"
fi

if grep -q -- '--vfs-cache-mode' "$NIX_FILE" && grep -q -- '--poll-interval' "$NIX_FILE" && grep -q -- '"NOTICE"' "$NIX_FILE"; then
  assert_pass "base flag set carries cache mode, poll interval, and NOTICE log level"
else
  assert_fail "base flag set carries cache mode, poll interval, and NOTICE log level" "one of the base five flags is missing from cloud-drives.nix"
fi

section "2" "deleted machinery stays deleted"

offenders="$(grep -n 'ExecStop' "$NIX_FILE" || true)"
if [ -z "$offenders" ]; then
  assert_pass "no ExecStop remains in cloud-drives.nix"
else
  assert_fail "no ExecStop remains in cloud-drives.nix" "$offenders"
fi

offenders="$(grep -n 'fusermount\|mkFusermountUnmount\|mkEnsureMountPoint' "$NIX_FILE" || true)"
if [ -z "$offenders" ]; then
  assert_pass "no fusermount unmount or mkdir helper remains"
else
  assert_fail "no fusermount unmount or mkdir helper remains" "$offenders"
fi

# Banned-pattern check (permitted form per the testing guidelines): no unit
# command may nest a command inside `sh -c '…'`, which is the construction
# that let lib.escapeShellArg's quotes be consumed by an outer parse.
# Comment lines are skipped, otherwise the WHY comments that DESCRIBE the
# defect would register as occurrences OF it.
offenders="$(awk -v pat="sh -c '" '$0 ~ pat && $0 !~ /^[[:space:]]*#/ { print NR ": " $0 }' "$NIX_FILE")"
if [ -z "$offenders" ]; then
  assert_pass "no sh -c quoting in generated unit commands"
else
  assert_fail "no sh -c quoting in generated unit commands" "$offenders"
fi

# Task 8 pivot: fuse-t's local NFSv4 server is its default mode, so the
# module passes no backend option, and the macFUSE FSKit extension machinery
# (registration, pluginkit) must never come back: its System Settings
# enablement reverted after every failed start.
if grep -qE 'backend=(fskit|nfs|smb)|registerFskitExtension|pluginkit' "$NIX_FILE"; then
  assert_fail "no backend flag or extension registration in the module" "found: $(grep -oE 'backend=[a-z]+|registerFskitExtension|pluginkit' "$NIX_FILE" | sort -u | tr '\n' ' ')"
else
  assert_pass "no backend flag or extension registration in the module"
fi

finish_tests
