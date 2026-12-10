#!/usr/bin/env bash
# Behavioral test for derive-host-age-key.sh: a host without the machine SSH key
# skips derivation instead of writing a key.
set -euo pipefail

SCRIPT_DIR="$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd -P)"
# shellcheck source=./test-lib.sh
. "$SCRIPT_DIR/test-lib.sh"

REPO_ROOT="$(CDPATH='' cd -- "$SCRIPT_DIR/../.." && pwd -P)"
DERIVE_HOST_AGE_KEY_SCRIPT="$REPO_ROOT/src/scripts/secrets/derive-host-age-key.sh"

# The destination is arg 3 of the script, which reads it before it decides whether
# to derive. The branch under test never writes it, so a per-run path is enough
# and nothing is created unless the runner happens to carry the host key.
AGE_KEY_DEST="${TMPDIR:-/tmp}/derive-host-age-key-test/machine.txt"

test_derive_host_age_key_skips_without_host_key() {
  if [ -f /etc/ssh/ssh_host_ed25519_key ]; then
    assert_pass "derive-host-age-key skip-without-host-key (skipped: host key present on runner)"
    return
  fi
  # The absent host key short-circuits before ssh-to-age, so a path that does
  # not exist proves the branch without creating or deleting a fixture.
  if "$DERIVE_HOST_AGE_KEY_SCRIPT" "/nonexistent/ssh-to-age" "user:test" "$AGE_KEY_DEST" >/dev/null 2>&1; then
    assert_pass "derive-host-age-key exits cleanly when host SSH key is absent"
  else
    assert_fail "derive-host-age-key exits cleanly when host SSH key is absent" "exit code $?"
  fi
}

test_derive_host_age_key_skips_without_host_key

finish_tests
