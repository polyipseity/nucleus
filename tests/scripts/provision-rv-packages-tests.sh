#!/usr/bin/env bash
# Tests for the rv package provisioner (generate-if-missing, --locked if present).
set -euo pipefail

SCRIPT_DIR="$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd -P)"
REPO_ROOT="$(CDPATH='' cd -- "$SCRIPT_DIR/../.." && pwd -P)"
# shellcheck source=./test-lib.sh
. "$SCRIPT_DIR/test-lib.sh"

require_command python3 "the test parses TOML-like output with python"

ENTRYPOINT="$REPO_ROOT/src/scripts/agents/provision-rv-packages.sh"

if [ ! -f "$ENTRYPOINT" ]; then
  # Red: the provisioner is not implemented yet.
  :
fi

WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

FAKE_RV="$WORK/fake-rv"
FAKE_RV_LOG="$WORK/fake-rv.log"
export FAKE_RV_LOG
cat >"$FAKE_RV" <<'FAKE'
#!/usr/bin/env bash
set -euo pipefail
printf '%s\n' "$*" >>"${FAKE_RV_LOG:?}"
case " $* " in
  *" sync --locked "*) touch rv.lock; exit 0 ;;
  *" sync "*) touch rv.lock; printf 'LOCKED\n' >rv.lock; exit 0 ;;
  *) exit 2 ;;
esac
FAKE
chmod +x "$FAKE_RV"

PROJECT="$WORK/project"
mkdir -p "$PROJECT"

# Absent manifest is a no-op.
: >"$FAKE_RV_LOG"
if "$ENTRYPOINT" "$PROJECT" "$FAKE_RV" >"$WORK/out1" 2>"$WORK/err1"; then
  if [ -s "$FAKE_RV_LOG" ]; then
    assert_fail 'absent manifest is a no-op' "rv was invoked: $(cat "$FAKE_RV_LOG")"
  else
    assert_pass 'absent manifest is a no-op'
  fi
else
  assert_fail 'absent manifest is a no-op' "rc=$? err=$(cat "$WORK/err1")"
fi

# Present manifest without rv hard-fails.
cat >"$PROJECT/rproject.toml" <<'TOML'
[project]
name = "test"
r_version = "4.6"
repositories = [{ alias = "P3M", url = "https://packagemanager.posit.co/cran/2026-11-01" }]
dependencies = []
TOML
if "$ENTRYPOINT" "$PROJECT" /nonexistent/rv >"$WORK/out2" 2>"$WORK/err2"; then
  assert_fail 'missing rv with a manifest hard-fails' 'exit 0'
else
  assert_pass 'missing rv with a manifest hard-fails'
fi

# Missing lockfile generates one.
: >"$FAKE_RV_LOG"
if "$ENTRYPOINT" "$PROJECT" "$FAKE_RV" >"$WORK/out3" 2>"$WORK/err3"; then
  if grep -q 'sync$' "$FAKE_RV_LOG" && [ -f "$PROJECT/rv.lock" ]; then
    assert_pass 'missing lockfile generates one'
  else
    assert_fail 'missing lockfile generates one' "log=$(cat "$FAKE_RV_LOG") lock=$([ -f "$PROJECT/rv.lock" ] && echo yes || echo no)"
  fi
else
  assert_fail 'missing lockfile generates one' "rc=$? err=$(cat "$WORK/err3")"
fi

# Present lockfile uses --locked.
: >"$FAKE_RV_LOG"
printf 'LOCKED\n' >"$PROJECT/rv.lock"
if "$ENTRYPOINT" "$PROJECT" "$FAKE_RV" >"$WORK/out4" 2>"$WORK/err4"; then
  if grep -q 'sync --locked' "$FAKE_RV_LOG"; then
    assert_pass 'present lockfile uses --locked'
  else
    assert_fail 'present lockfile uses --locked' "log=$(cat "$FAKE_RV_LOG")"
  fi
else
  assert_fail 'present lockfile uses --locked' "rc=$? err=$(cat "$WORK/err4")"
fi

if [ "$TESTS_FAILED" -gt 0 ]; then
  printf 'FAILED %s/%s\n' "$TESTS_FAILED" "$((TESTS_PASSED + TESTS_FAILED))"
  exit 1
fi
printf 'PASSED %s\n' "$TESTS_PASSED"
