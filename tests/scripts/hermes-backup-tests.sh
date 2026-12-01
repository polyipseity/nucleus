#!/usr/bin/env bash
# Hermes backup wrappers, restore guard, and apply-only restore call.
# Fixtures only: no case touches this host's live Hermes home.

set -Eeuo pipefail

SCRIPT_DIR="$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd -P)"
# shellcheck source=./test-lib.sh
. "$SCRIPT_DIR/test-lib.sh"
ensure_safe_rm_env

REPO_ROOT="${NUCLEUS_REPO_ROOT:-$(CDPATH='' cd -- "$SCRIPT_DIR/../.." && pwd -P)}"
readonly REPO_ROOT

require_command python "service and module wiring checks are Python-based"
require_command jq "the manifest check reads services.json"

TMP_ROOT="$(mktemp -d)"
readonly TMP_ROOT
trap 'rm -rf "$TMP_ROOT"' EXIT

STUB_BIN="$TMP_ROOT/bin"
FAKE_HOME="$TMP_ROOT/home"
FAKE_HERMES_HOME="$FAKE_HOME/.hermes"
CALL_LOG="$TMP_ROOT/hermes-args.log"
BACKUP_DIR="$FAKE_HOME/data/hermes-agent/backups"
readonly STUB_BIN FAKE_HOME FAKE_HERMES_HOME CALL_LOG BACKUP_DIR

mkdir -p "$STUB_BIN" "$FAKE_HERMES_HOME" "$BACKUP_DIR"

cat >"$STUB_BIN/hermes" <<'SH'
#!/bin/sh
set -eu
printf '%s\n' "$@" >>"$HERMES_TEST_LOG"
SH
chmod 700 "$STUB_BIN/hermes"

reset_log() {
  : >"$CALL_LOG"
}

run_backup() {
  HOME="$FAKE_HOME" HERMES_HOME="$FAKE_HERMES_HOME" PATH="$STUB_BIN:$PATH" \
    HERMES_TEST_LOG="$CALL_LOG" bash "$REPO_ROOT/src/scripts/agents/hermes-backup.sh" "$1"
}

run_restore() {
  HOME="$FAKE_HOME" HERMES_HOME="$FAKE_HERMES_HOME" PATH="$STUB_BIN:$PATH" \
    HERMES_TEST_LOG="$CALL_LOG" bash "$REPO_ROOT/src/scripts/agents/hermes-restore.sh" "$@"
}

section 1 "POSIX backup wrapper"

reset_log
if run_backup full; then
  assert_pass "full backup wrapper succeeds with a stub CLI"
else
  assert_fail "full backup wrapper succeeds with a stub CLI" "wrapper exited non-zero"
fi

if [ "$(sed -n '1p' "$CALL_LOG")" = "backup" ] &&
  [ "$(sed -n '2p' "$CALL_LOG")" = "-o" ] &&
  [ -n "$(sed -n '3p' "$CALL_LOG")" ] &&
  [ "$(sed -n '4p' "$CALL_LOG")" = "-k" ] &&
  [ "$(sed -n '5p' "$CALL_LOG")" = "3" ]; then
  assert_pass "full backup calls hermes backup -o <archive> -k 3"
else
  assert_fail "full backup calls hermes backup -o <archive> -k 3" "argv: $(tr '\n' ' ' <"$CALL_LOG")"
fi

_full_output="$(sed -n '3p' "$CALL_LOG")"
case "$_full_output" in
"$BACKUP_DIR/hermes-backup-full-"*.zip) ;;
*)
  _full_output="unexpected: $_full_output"
  ;;
esac
if [ "$_full_output" != "unexpected: $_full_output" ]; then
  assert_pass "full backup writes under the full prefix in the data backup tree"
else
  assert_fail "full backup writes under the full prefix in the data backup tree" "$_full_output"
fi

reset_log
if run_backup quick; then
  assert_pass "quick backup wrapper succeeds with a stub CLI"
else
  assert_fail "quick backup wrapper succeeds with a stub CLI" "wrapper exited non-zero"
fi

if [ "$(tr '\n' ' ' <"$CALL_LOG")" = "backup --quick " ]; then
  assert_pass "quick backup calls hermes backup --quick without -o or -k"
else
  assert_fail "quick backup calls hermes backup --quick without -o or -k" "argv: $(tr '\n' ' ' <"$CALL_LOG")"
fi

if _keep20_check="$(
  python - "$REPO_ROOT" 2>&1 <<'PY'
import sys
from pathlib import Path

root = Path(sys.argv[1])
files = (
    "src/scripts/agents/hermes-backup.sh",
    "src/scripts/agents/hermes-backup.ps1",
    "src/platforms/macOS/modules/launchd-agents.nix",
    "src/platforms/NixOS/modules/default.nix",
    "src/hosts/Windows/system/scheduler.dsc.yml",
    "src/hosts/MacBook/MANUAL.md",
    "src/hosts/NixOS/MANUAL.md",
    "src/hosts/Windows/MANUAL.md",
)
for rel in files:
    text = (root / rel).read_text(encoding="utf-8")
    if "keep 20" not in text:
        raise SystemExit(f"{rel} does not document upstream keep 20")
    for stale in ("under upstream retention", "with its own retention", "keeps its own snapshots"):
        if stale in text:
            raise SystemExit(f"{rel} still says '{stale}'")
PY
)"; then
  assert_pass "quick keep 20 is stated in wrappers, platform comments, and MANUALs"
else
  assert_fail "quick keep 20 is stated in wrappers, platform comments, and MANUALs" "$_keep20_check"
fi

section 2 "POSIX restore guard"

_older="$BACKUP_DIR/hermes-backup-full-20260101-000000.zip"
_newer="$BACKUP_DIR/hermes-backup-full-20260102-000000.zip"
printf '%s\n' fixture >"$_older"
printf '%s\n' fixture >"$_newer"
touch -t 202601010000.00 "$_older"
touch -t 202601020000.00 "$_newer"
printf '%s\n' fixture >"$FAKE_HERMES_HOME/state.db"
touch -t 202601030000.00 "$FAKE_HERMES_HOME/state.db"

reset_log
if _refusal="$(run_restore 2>&1)"; then
  assert_fail "restore refuses a newer live database" "restore exited zero"
else
  assert_pass "restore refuses a newer live database"
fi
if [ -s "$CALL_LOG" ]; then
  assert_fail "refused restore does not call hermes import" "stub was called"
else
  assert_pass "refused restore does not call hermes import"
fi
case "$_refusal" in
*newer*) assert_pass "refusal names the newer live state" ;;
*) assert_fail "refusal names the newer live state" "$_refusal" ;;
esac

touch -t 202601010000.00 "$FAKE_HERMES_HOME/state.db"
reset_log
if run_restore; then
  assert_pass "restore accepts an archive newer than live state"
else
  assert_fail "restore accepts an archive newer than live state" "wrapper exited non-zero"
fi
if [ "$(sed -n '1p' "$CALL_LOG")" = "import" ] &&
  [ "$(sed -n '2p' "$CALL_LOG")" = "$_newer" ] &&
  [ "$(sed -n '3p' "$CALL_LOG")" = "--force" ]; then
  assert_pass "restore imports the newest full archive with --force"
else
  assert_fail "restore imports the newest full archive with --force" "argv: $(tr '\n' ' ' <"$CALL_LOG")"
fi

touch -t 202601030000.00 "$FAKE_HERMES_HOME/state.db"
reset_log
if run_restore --force; then
  assert_pass "--force overrides the newer-state guard"
else
  assert_fail "--force overrides the newer-state guard" "wrapper exited non-zero"
fi

section 3 "Apply restore gating"

MODULE="$REPO_ROOT/src/modules/hermes-agent.nix"
readonly MODULE

if _windows_gate_check="$(
  python - "$REPO_ROOT" 2>&1 <<'PY'
import sys
from pathlib import Path

root = Path(sys.argv[1])
module = (root / "src/platforms/Windows/modules/user/Sync-HermesConfig.ps1").read_text(encoding="utf-8")
helper = root / "src/scripts/agents/hermes-restore.ps1"
if "function Invoke-HermesRestore" not in module:
    raise SystemExit("Windows apply has no restore boundary")
if "hermes-restore.ps1" not in module:
    raise SystemExit("Windows restore boundary does not name the helper")
if not helper.is_file():
    raise SystemExit(f"restore helper is missing at {helper}")
provision_at = module.find("$hermesConfigLinks")
call_at = module.find("Invoke-HermesRestore", module.find("function Sync-HermesConfig"))
if provision_at < 0 or call_at < 0 or call_at > provision_at:
    raise SystemExit("Windows restore call is not before config provisioning")
PY
)"; then
  assert_pass "Windows apply calls the shipped restore helper before config provisioning"
else
  assert_fail "Windows apply calls the shipped restore helper before config provisioning" "$_windows_gate_check"
fi

if _gate_check="$(
  python - "$MODULE" "$TMP_ROOT/restore-gate.sh" 2>&1 <<'PY'
import sys
from pathlib import Path

text = Path(sys.argv[1]).read_text(encoding="utf-8")
begin = "# hermes-restore-shell-begin"
end = "# hermes-restore-shell-end"
if begin not in text or end not in text:
    raise SystemExit("module has no restore gate markers")
body = text[text.index(begin) : text.index(end) + len(end)]
lines = [line[4:] if line.startswith("    ") else line for line in body.splitlines()]
Path(sys.argv[2]).write_text("\n".join(lines) + "\n", encoding="utf-8")
PY
)"; then
  assert_pass "restore gate extracts from the module"
else
  assert_fail "restore gate extracts from the module" "$_gate_check"
fi

cat >"$TMP_ROOT/stub-restore.sh" <<'SH'
#!/bin/sh
set -eu
printf 'restore\n' >>"$HERMES_TEST_LOG"
SH
chmod 700 "$TMP_ROOT/stub-restore.sh"

mkdir -p "$TMP_ROOT/empty-home/.hermes" "$TMP_ROOT/empty-home/data/hermes-agent/backups"
printf '%s\n' fixture >"$TMP_ROOT/empty-home/data/hermes-agent/backups/hermes-backup-full-20260104-000000.zip"
reset_log
if HOME="$TMP_ROOT/empty-home" HERMES_TEST_LOG="$CALL_LOG" PATH="$STUB_BIN:$PATH" \
  sh "$TMP_ROOT/restore-gate.sh" "$TMP_ROOT/empty-home/.hermes" "$TMP_ROOT/stub-restore.sh"; then
  assert_pass "restore gate runs for an empty home with a full archive"
else
  assert_fail "restore gate runs for an empty home with a full archive" "gate exited non-zero"
fi
if [ "$(cat "$CALL_LOG")" = "restore" ]; then
  assert_pass "empty home with an archive calls the restore helper"
else
  assert_fail "empty home with an archive calls the restore helper" "stub was not called"
fi

# A first-provision host has no archive yet. The gate must notice that and let
# the rest of activation continue seeding instead of hard-failing.
mkdir -p "$TMP_ROOT/fresh-home/.hermes"
reset_log
if HOME="$TMP_ROOT/fresh-home" HERMES_TEST_LOG="$CALL_LOG" PATH="$STUB_BIN:$PATH" \
  sh "$TMP_ROOT/restore-gate.sh" "$TMP_ROOT/fresh-home/.hermes" "$TMP_ROOT/stub-restore.sh"; then
  assert_pass "restore gate succeeds for a fresh home with no archive"
else
  assert_fail "restore gate succeeds for a fresh home with no archive" "gate exited non-zero"
fi
if [ ! -s "$CALL_LOG" ]; then
  assert_pass "fresh home with no archive does not call the restore helper"
else
  assert_fail "fresh home with no archive does not call the restore helper" "stub was called"
fi

printf '%s\n' fixture >"$TMP_ROOT/empty-home/.hermes/state.db"
reset_log
if HOME="$TMP_ROOT/empty-home" HERMES_TEST_LOG="$CALL_LOG" \
  sh "$TMP_ROOT/restore-gate.sh" "$TMP_ROOT/empty-home/.hermes" "$TMP_ROOT/stub-restore.sh"; then
  assert_pass "restore gate skips a home with state.db"
else
  assert_fail "restore gate skips a home with state.db" "gate exited non-zero"
fi
if [ ! -s "$CALL_LOG" ]; then
  assert_pass "existing state.db does not call the restore helper"
else
  assert_fail "existing state.db does not call the restore helper" "stub was called"
fi

section 4 "Hermes home and service registry wiring"

if _file_provisioning_check="$(
  python - "$MODULE" 2>&1 <<'PY'
import sys
from pathlib import Path

text = Path(sys.argv[1]).read_text(encoding="utf-8")
required = (
    '"$_seed" "$HOME/.hermes/config.yaml"',
    '"$_seed" "$HOME/.hermes/profiles/gateway/config.yaml"',
)
missing = [line for line in required if line not in text]
if missing:
    raise SystemExit("missing provisioning: " + ", ".join(missing))
if '_seed_local "$HOME/.hermes/config.yaml"' in text:
    raise SystemExit("config.yaml is still copied as a local file")
for rel in ("SOUL.md", "profiles/gateway/SOUL.md"):
    if f'_seed_local "$HOME/.hermes/{rel}"' in text:
        raise SystemExit(f"activation seeds Hermes-owned {rel}")
if 'selectFile "hermes" "SOUL.md"' in text:
    raise SystemExit("activation selects Hermes-owned SOUL.md for seeding")
PY
)"; then
  assert_pass "config.yaml is a writable symlink and SOUL.md is not seeded"
else
  assert_fail "config.yaml is a writable symlink and SOUL.md is not seeded" "$_file_provisioning_check"
fi
# shellcheck disable=SC2016 # reason: literal Nix source text matched by grep -F, not a shell expansion
if grep -Fq 'mkdir -p "${config.home.homeDirectory}/.hermes"' "$MODULE"; then
  assert_pass "Hermes home is created as a real directory"
else
  assert_fail "Hermes home is created as a real directory" "no mkdir for ~/.hermes"
fi

if _guard_check="$(
  python - "$MODULE" "$TMP_ROOT/prepare-guard.sh" 2>&1 <<'PY'
import re
import sys
from pathlib import Path

text = Path(sys.argv[1]).read_text(encoding="utf-8")
block = text[
    text.index("home.activation.prepareHermesProfileDirs"):text.index(
        "home.activation.seedHermesUserConfig"
    )
]
body = re.search(r"entryBefore.*?''(.*?)''", block, re.S)
if body is None:
    raise SystemExit("prepare block has no shell body")
shell = body.group(1).replace("${config.home.homeDirectory}", "$HOME")
Path(sys.argv[2]).write_text(shell + "\n", encoding="utf-8")
PY
)"; then
  assert_pass "POSIX prepare body extracts for the symlink guard test"
else
  assert_fail "POSIX prepare body extracts for the symlink guard test" "$_guard_check"
fi

mkdir -p "$TMP_ROOT/guard-home"
ln -s "$TMP_ROOT/no-such-hermes-target" "$TMP_ROOT/guard-home/.hermes"
if _guard_output="$(HOME="$TMP_ROOT/guard-home" sh "$TMP_ROOT/prepare-guard.sh" 2>&1)"; then
  assert_fail "POSIX apply refuses an old ~/.hermes symlink" "guard exited zero"
else
  assert_pass "POSIX apply refuses an old ~/.hermes symlink"
fi
case "$_guard_output" in
*symlink*"move it aside"*) assert_pass "POSIX symlink guard names the operator remedy" ;;
*) assert_fail "POSIX symlink guard names the operator remedy" "$_guard_output" ;;
esac

if _service_check="$(
  python - "$REPO_ROOT" 2>&1 <<'PY'
import json
import sys
from pathlib import Path

root = Path(sys.argv[1])
services = json.loads((root / "src/modules/services.json").read_text(encoding="utf-8"))
for name, prefix in (("hermes-backup-full", "full"), ("hermes-backup-quick", "quick")):
    entry = services.get(name)
    if entry is None:
        raise SystemExit(f"{name} is absent from services.json")
    if entry.get("firing") != "timer":
        raise SystemExit(f"{name} is not a timer oneshot")
    if entry.get("logging", {}).get("capture") != "all":
        raise SystemExit(f"{name} does not capture logs")
    log_dirs = entry["logging"].get("dirs", {}).get("user", [])
    if log_dirs != [name]:
        raise SystemExit(f"{name} logging dir is {log_dirs}")
    for host, expected_type in (
        ("MacBook", "macos-launchctl"),
        ("NixOS", "nixos-systemctl"),
        ("Windows", "windows-schtask"),
    ):
        host_entry = entry.get("hosts", {}).get(host, {})
        if host_entry.get("type") != expected_type:
            raise SystemExit(f"{name}/{host}: type is {host_entry.get('type')}")
        if host_entry.get("scope") != "user":
            raise SystemExit(f"{name}/{host}: scope is {host_entry.get('scope')}")

mac = (root / "src/platforms/macOS/modules/launchd-agents.nix").read_text(encoding="utf-8")
nixos = (root / "src/platforms/NixOS/modules/default.nix").read_text(encoding="utf-8")
windows = (root / "src/hosts/Windows/system/scheduler.dsc.yml").read_text(encoding="utf-8")
for name in ("hermes-backup-full", "hermes-backup-quick"):
    if name not in mac or name not in nixos or name not in windows:
        raise SystemExit(f"{name} is missing a platform unit")
PY
)"; then
  assert_pass "both backup oneshots are registered on all three hosts"
else
  assert_fail "both backup oneshots are registered on all three hosts" "$_service_check"
fi

finish_tests
