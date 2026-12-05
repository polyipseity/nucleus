#!/usr/bin/env bash
# Tests for src/scripts/completions/gen-completions.sh: --help contract, --check determinism,
# idempotent regeneration, the suite not touching the tracked completions tree, 14-command
# coverage, generated headers + zsh syntax,
# update lockfile --list-* dynamic wiring, flag-extraction correctness pins,
# spec-word escaping of shell metacharacters in subcommand descriptions, and the
# hand-coded subcommand lists (config, vm): the zsh table against
# the app's scripts/<cmd>.sh dispatch, the PowerShell array against the app's
# scripts/<cmd>.ps1 subcommand constraint. The ported utils list is compared
# against the CLI spec and the profile completer instead, as are svc, gc, and
# logs.
#
# Also guards the PowerShell twin (src/scripts/completions/gen-completions.ps1):
# its command list matches the canonical set, every Register-ArgumentCompleter
# target in profile.ps1 is a canonical command, every flag inventory the profile
# references is defined in it, and the generated utils inventory matches the zsh
# flag set.

set -euo pipefail

SCRIPT_DIR="$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)"
REPO_ROOT="$(CDPATH='' cd -- "$SCRIPT_DIR/../.." && pwd -P)"
# shellcheck source=./test-lib.sh
. "$SCRIPT_DIR/test-lib.sh"

cd "$REPO_ROOT"

require_command pwsh "gen-completions: PowerShell generator (profile.ps1 completer inventory)"
require_command zsh "gen-completions: zsh parses the generated completions"

_gen_script="src/scripts/completions/gen-completions.sh"
_COMPLETIONS_DIR="src/modules/completions/zsh"
# The PowerShell-side generated artifacts these tests cross-check.
_ps_gen_script="src/scripts/completions/gen-completions.ps1"
_profile_ps1="src/scripts/shell/profile.ps1"

# The canonical nucleus-* command set comes from the committed manifest.
# A nix-capable host must keep that manifest identical to the flake-derived set.
require_command jq "gen-completions: jq is required to read the nucleus command manifest"
require_command nix "gen-completions: nix eval is required to verify the nucleus command manifest against the flake"
_sys_t="$(nix config show system)"
_NUCLEUS_COMMANDS=()
while IFS= read -r _cmd_t; do
  [ -n "$_cmd_t" ] || continue
  _NUCLEUS_COMMANDS+=("$_cmd_t")
done < <(jq -r '.commands[]' "$REPO_ROOT/src/modules/completions/nucleus-apps.json")
if [ "${#_NUCLEUS_COMMANDS[@]}" -eq 0 ]; then
  assert_fail "gen-completions: read nucleus command manifest" "could not read nucleus command list from src/modules/completions/nucleus-apps.json"
  finish_tests
fi
_manifest_out="$(nix build --no-link --print-out-paths "$REPO_ROOT/src#nucleus-apps" 2>/dev/null || true)"
if [ -n "$_manifest_out" ] && cmp -s "$_manifest_out" "$REPO_ROOT/src/modules/completions/nucleus-apps.json"; then
  assert_pass "gen-completions: nucleus command manifest matches flake derivation"
else
  assert_fail "gen-completions: nucleus command manifest matches flake derivation" "manifest differs from ./src#nucleus-apps"
fi

# Marker for the no-touch assertion (case 14): plain mktemp, outside the tracked
# tree, timestamped before anything in the suite can generate. The one-second
# buffer keeps a same-second write from sharing the marker's timestamp and
# escaping find -newer on a one-second-granularity filesystem. The manifest
# beside it is the deletion half of that assertion: a removed file has no mtime
# left to compare, so it can only be caught by its absence from the file list.
_tree_marker="$(mktemp)"
_tree_files_before="$(find src/modules/completions -type f | LC_ALL=C sort)"
sleep 1

# 1. --help exits 0 and prints a usage: line.
if _help_out="$(bash "$_gen_script" --help 2>&1)" && grep -q '^usage: ' <<<"$_help_out"; then
  assert_pass "gen-completions: --help exits 0 and prints usage line"
else
  assert_fail "gen-completions: --help contract" "exit code or usage line missing"
fi

# 2. Idempotency via --check: it regenerates into a temp dir and exits 0 only
#    when every generated file matches the tracked tree byte-for-byte, which is
#    the same invocation check step 10 runs, and it never writes the real tree.
_tmp_stub_repo="$(mktemp -d)"
trap 'rm -rf "$_tree_marker" "$_tmp_stub_repo"' EXIT
if bash "$_gen_script" --check >/dev/null 2>&1; then
  assert_pass "gen-completions: regeneration via --check is byte-identical"
else
  assert_fail "gen-completions: idempotency via --check" "regenerated output differs from the tracked tree"
fi

# 3. Coverage: every command has a zsh completion file.
_coverage_ok=1
for _cmd in "${_NUCLEUS_COMMANDS[@]}"; do
  if [ ! -f "$_COMPLETIONS_DIR/_nucleus-$_cmd" ]; then
    assert_fail "gen-completions: coverage" "missing $_COMPLETIONS_DIR/_nucleus-$_cmd"
    _coverage_ok=0
  fi
done
if [ "$_coverage_ok" -eq 1 ]; then
  assert_pass "gen-completions: all ${#_NUCLEUS_COMMANDS[@]} commands have zsh completion files"
fi

# 4. Generated headers and zsh syntax on every host.
_gen_ok=1
for _zsh_f in "$_COMPLETIONS_DIR"/_nucleus "$_COMPLETIONS_DIR"/_nucleus-*; do
  [ -f "$_zsh_f" ] || continue
  _name="$(basename "$_zsh_f")"
  if ! grep -q '^# GENERATED by src/scripts/completions/gen-completions.sh' "$_zsh_f"; then
    assert_fail "gen-completions: generated header" "$_name lacks GENERATED header"
    _gen_ok=0
  fi
  # check-suppress:suppression_doc: zsh -n stderr is not needed; the exit code decides the assertion.
  if ! zsh -n "$_zsh_f" 2>/dev/null; then
    assert_fail "gen-completions: zsh -n" "$_name syntax error"
    _gen_ok=0
  fi
done
if [ "$_gen_ok" -eq 1 ]; then
  assert_pass "gen-completions: all generated files have headers and pass zsh -n"
fi

# 5. update lockfile dynamic value completion via --list-sections (B5: must use lockfile subcommand).
if grep -q "_call_program 'sections' nucleus-update lockfile --list-sections" "$_COMPLETIONS_DIR/_nucleus-update" &&
  grep -qE -- "--sections(\[[^]]*\])?:sections( name)?:->sections" "$_COMPLETIONS_DIR/_nucleus-update"; then
  assert_pass "gen-completions: update lockfile --sections dynamic wiring"
else
  assert_fail "gen-completions: update lockfile --sections wiring" "missing _call_program/->sections or wrong provider command"
fi

# 5b. E1/E2: svc endpoint has two independent completable arguments (services + endpoints).
if grep -q "1:service:_nucleus_svc_services" "$_COMPLETIONS_DIR/_nucleus-svc" &&
  grep -q "2:name:->endpoints" "$_COMPLETIONS_DIR/_nucleus-svc" &&
  grep -q '^  endpoints)$' "$_COMPLETIONS_DIR/_nucleus-svc" &&
  grep -q '_call_program .*endpoints.*nucleus-svc endpoint --list-endpoints' "$_COMPLETIONS_DIR/_nucleus-svc"; then
  assert_pass "gen-completions: svc endpoint has two independent dynamic providers"
else
  assert_fail "gen-completions: svc endpoint dual providers" "missing service/endpoints wiring"
fi

# 5c. E2: steps provider wired for --only-steps on check and test.
if grep -q -- '--only-steps' "$_COMPLETIONS_DIR/_nucleus-check" &&
  grep -qF -- '->steps' "$_COMPLETIONS_DIR/_nucleus-check" &&
  grep -qF -- "nucleus-check --list-steps" "$_COMPLETIONS_DIR/_nucleus-check" &&
  grep -q -- '--only-steps' "$_COMPLETIONS_DIR/_nucleus-test" &&
  grep -qF -- '->steps' "$_COMPLETIONS_DIR/_nucleus-test" &&
  grep -qF -- "nucleus-test --list-steps" "$_COMPLETIONS_DIR/_nucleus-test"; then
  assert_pass "gen-completions: steps provider wired for check and test"
else
  assert_fail "gen-completions: steps provider wiring" "missing --only-steps ->steps or steps handler"
fi

# 5d. E2: services provider does not read services.json (uses CLI).
if grep -q 'nucleus-svc --list-services' "$_COMPLETIONS_DIR/_nucleus-svc" &&
  ! grep -q 'services.json' "$_COMPLETIONS_DIR/_nucleus-svc"; then
  assert_pass "gen-completions: services provider uses CLI, not services.json"
else
  assert_fail "gen-completions: services provider source" "services.json still referenced or CLI call missing"
fi

# 6. Spec-driven generation sanity: key flags/subcommands/structure present and
#    no tool-internal flags leak into completions.
if grep -q -- '--ai-sync' "$_COMPLETIONS_DIR/_nucleus-apply" &&
  grep -q -- 'health-check' "$_COMPLETIONS_DIR/_nucleus-apply" &&
  grep -q -- 'audit-store' "$_COMPLETIONS_DIR/_nucleus-apply" &&
  grep -q -- 'status' "$_COMPLETIONS_DIR/_nucleus-apply" &&
  grep -qE -- "'\{-q,--quiet\}|--quiet" "$_COMPLETIONS_DIR/_nucleus-test" &&
  grep -q -- '--verbose' "$_COMPLETIONS_DIR/_nucleus-test" &&
  grep -q -- '--fail-fast' "$_COMPLETIONS_DIR/_nucleus-test" &&
  grep -q -- '--only-steps' "$_COMPLETIONS_DIR/_nucleus-test" &&
  grep -q -- '--help' "$_COMPLETIONS_DIR/_nucleus-utils" &&
  grep -q -- '--rm-bak' "$_COMPLETIONS_DIR/_nucleus-utils" &&
  ! grep -qE -- '--(arg|argjson)' "$_COMPLETIONS_DIR/_nucleus-config" &&
  ! grep -qE -- "'--(arg|argjson|max-time|contimeout|import|all)(\[|:|')" "$_COMPLETIONS_DIR"/_nucleus-*; then
  assert_pass "gen-completions: spec-driven flags and subcommands are present"
else
  assert_fail "gen-completions: flag extraction" "flag set deviates from the authoritative table"
fi

# 7. Merged subcommand coverage: parent completion files enumerate their
#    subcommands after the command-surface merge (check packer/sh/pwsh,
#    gc cleanup-nix/logs/preferences, apply health-check/audit-store, cloud
#    setup/reset/sync/status/restart, update lockfile).
_sub_ok=1
for _s in packer sh pwsh; do
  grep -qw -- "$_s" "$_COMPLETIONS_DIR/_nucleus-check" || {
    assert_fail "gen-completions: subcommand" "check missing $_s"
    _sub_ok=0
  }
done
for _s in cleanup-nix logs preferences; do
  grep -qw -- "$_s" "$_COMPLETIONS_DIR/_nucleus-gc" || {
    assert_fail "gen-completions: subcommand" "gc missing $_s"
    _sub_ok=0
  }
done
for _s in health-check audit-store; do
  grep -qw -- "$_s" "$_COMPLETIONS_DIR/_nucleus-apply" || {
    assert_fail "gen-completions: subcommand" "apply missing $_s"
    _sub_ok=0
  }
done
for _s in setup reset sync status restart; do
  grep -qw -- "$_s" "$_COMPLETIONS_DIR/_nucleus-cloud" || {
    assert_fail "gen-completions: subcommand" "cloud missing $_s"
    _sub_ok=0
  }
done
if grep -qw -- repair "$_COMPLETIONS_DIR/_nucleus-cloud"; then
  assert_fail "gen-completions: subcommand" "cloud still offers the deleted repair"
  _sub_ok=0
fi
for _s in update lockfile; do
  grep -qw -- "$_s" "$_COMPLETIONS_DIR/_nucleus-update" || {
    assert_fail "gen-completions: subcommand" "update missing $_s"
    _sub_ok=0
  }
done
if [ "$_sub_ok" -eq 1 ]; then
  assert_pass "gen-completions: merged subcommands covered by parent completions"
fi

# 8. _nucleus dispatcher completes `nucleus-<TAB>` with every command name.
_disp_file="$_COMPLETIONS_DIR/_nucleus"
if grep -q '^#compdef nucleus-$' "$_disp_file" &&
  grep -qw 'apply' "$_disp_file" &&
  grep -qw 'check' "$_disp_file" &&
  grep -qw 'cloud' "$_disp_file" &&
  grep -qw 'gc' "$_disp_file" &&
  grep -qw 'update' "$_disp_file" &&
  grep -qw 'vm' "$_disp_file"; then
  assert_pass "gen-completions: _nucleus dispatcher lists commands"
else
  assert_fail "gen-completions: _nucleus dispatcher" "missing #compdef nucleus- or command names"
fi

# 9. Description text with shell metacharacters must survive quoting in the
#     spec-driven generator. Subcommand descriptions are emitted inside
#     single-quoted zsh array elements and escaped by the generator.
_fx_repo="$_tmp_stub_repo/repo"
mkdir -p "$_fx_repo/src/modules/completions" "$_fx_repo/scripts"
for _cmd in "${_NUCLEUS_COMMANDS[@]}"; do
  case "$_cmd" in
  camilladsp-heartbeat) _stub_dir="$_fx_repo/src/scripts/services" ;;
  *) _stub_dir="$_fx_repo/scripts" ;;
  esac
  mkdir -p "$_stub_dir"
  {
    printf '#!/usr/bin/env bash\n'
    # shellcheck disable=SC2016 # reason: ${1:-} is literal script content written to the stub, not expanded here.
    printf 'case "${1:-}" in --help) echo "usage: nucleus-%s";; esac\n' "$_cmd"
  } >"$_stub_dir/$_cmd.sh"
  chmod +x "$_stub_dir/$_cmd.sh"
done
_fx_desc="Strip a file's \"\$HOME\" metadata"
cat >"$_fx_repo/src/modules/completions/nucleus-apps.json" <<'JSON'
{"$schema":"./nucleus-apps.schema.json","commands":["utils"]}
JSON
python3 - "$_fx_repo/src/modules/completions/nucleus-cli-spec.json" "$_fx_desc" <<'PY'
import json, sys
p, desc = sys.argv[1], sys.argv[2]
spec = {
  "$schema": "./nucleus-cli-spec.schema.json",
  "apps": [{
    "name": "utils",
    "summary": "Grouped nucleus user utilities.",
    "globalFlags": [{"long": "--help", "takesValue": False, "short": "-h", "description": "Show usage"}],
    "subcommands": [{
      "name": "optimize-pdf",
      "description": desc,
      "flags": [],
      "positionals": []
    }]
  }]
}
with open(p, "w") as f:
    json.dump(spec, f)
PY

_fx_decode() {
  local _f="$1"
  if grep -q '1:subcommand:->subcmd' "$_f" 2>/dev/null; then
    awk '/_subcmds=\(/,/^[[:space:]]*\)/ {print}' "$_f" | zsh -c 'typeset -a _subcmds; eval "$(cat)"; printf "%s\n" "${_subcmds[1]#*:}"' 2>/dev/null
  else
    local _spec
    _spec="$(grep -oE "'1:subcommand:.*'" "$_f" | head -n1)" || return 1
    [ -n "$_spec" ] || return 1
    printf '%s\n' "$_spec" | zsh -c '
      eval "spec=$(cat)"
      action="${spec#*:*:}"
      eval "ws=( ${action[3,-3]} )"
      printf "%s\n" "${ws[2]}"
    ' 2>/dev/null
  fi
}

_fx_gen_rc=0
NUCLEUS_REPO_ROOT="$_fx_repo" NUCLEUS_COMPLETIONS_COMMANDS="utils" bash "$_gen_script" >/dev/null 2>&1 || _fx_gen_rc=$?
_fx_file="$_fx_repo/src/modules/completions/zsh/_nucleus-utils"
if [ "$_fx_gen_rc" -ne 0 ]; then
  assert_fail "gen-completions: metacharacters in a subcommand description" "generator exited $_fx_gen_rc against the stub repo root"
else
  # check-suppress:suppression_doc: zsh -n stderr is not needed; the exit code decides the assertion.
  if zsh -n "$_fx_file" 2>/dev/null; then
    assert_pass "gen-completions: metacharacters keep the generated file valid zsh"
  else
    assert_fail "gen-completions: metacharacter syntax" "generated $_fx_file fails zsh -n"
  fi
  if _fx_decoded="$(_fx_decode "$_fx_file" 2>/dev/null || true)" && [ "$_fx_decoded" = "$_fx_desc" ]; then
    assert_pass "gen-completions: metacharacters survive both quoting layers"
  else
    assert_fail "gen-completions: metacharacter round-trip" "expected '$_fx_desc', got '${_fx_decoded-}'"
  fi
fi

# 10. The PowerShell twin's command list must be the canonical set. It is the
#     list that decides which $nucleus<Cmd>Flags inventories exist, so a command
#     missing here loses its flag completion silently.
_ps_commands="$(pwsh -NoLogo -NoProfile -NonInteractive -File "$_ps_gen_script" -ListCommands | tr -d '\r' | LC_ALL=C sort)"
# The PowerShell twin derives the Windows command list from the flake via
# gen-completions.ps1 -ListCommands (excluding POSIX-only daemon entry points).
_expected_commands="$(printf '%s\n' "${_NUCLEUS_COMMANDS[@]}" | grep -vx -- 'camilladsp-heartbeat' | LC_ALL=C sort)"
if [ "$_ps_commands" = "$_expected_commands" ]; then
  assert_pass "gen-completions.ps1: command list matches the canonical set"
else
  assert_fail "gen-completions.ps1: command list" "ps-only: $(comm -13 <(printf '%s\n' "$_expected_commands") <(printf '%s\n' "$_ps_commands") | tr '\n' ' ')|missing: $(comm -23 <(printf '%s\n' "$_expected_commands") <(printf '%s\n' "$_ps_commands") | tr '\n' ' ')"
fi

# 11. Every flag inventory profile.ps1 REFERENCES must be DEFINED in it. The
#     generated region is the only definition site, so a completer naming a
#     variable the generator no longer emits completes nothing at all. This is
#     the exact shipped regression: the utils completer existed while the
#     generator had dropped utils from its command list, and the old name-anywhere
#     check matched the reference in the completer body.
_refs="$(grep -oE '[$]nucleus[A-Za-z0-9]*Flags' "$_profile_ps1" | LC_ALL=C sort -u || true)"
_undefined_vars=""
while IFS= read -r _ref; do
  [ -n "$_ref" ] || continue
  if ! grep -qE "^[$]${_ref#\$}[[:space:]]*=" "$_profile_ps1"; then
    _undefined_vars="${_undefined_vars}${_undefined_vars:+ }$_ref"
  fi
done <<<"$_refs"
# WHY: the _refs non-empty clause keeps a broken extractor from passing this
# vacuously (nothing referenced, nothing undefined).
if [ -z "$_undefined_vars" ] && [ -n "$_refs" ]; then
  assert_pass "profile.ps1: every referenced flag inventory is defined"
else
  assert_fail "profile.ps1: referenced flag inventories" "nothing defines: ${_undefined_vars:-<no $nucleus*Flags references found>}"
fi

# 12. Every completer entry targets a canonical command: a registration for a
#     command that is not part of the nucleus surface is dead code that can also
#     reference an inventory nothing defines.
_targets="$(grep -oE '^Register-ArgumentCompleter -CommandName nucleus-[a-z0-9-]+' "$_profile_ps1" | awk '{print $3}' | sed 's/^nucleus-//' | LC_ALL=C sort -u || true)"
if [ "$_targets" = "$_expected_commands" ]; then
  assert_pass "profile.ps1: completer targets match the canonical command set"
else
  assert_fail "profile.ps1: completer targets" "extra: $(comm -23 <(printf '%s\n' "$_targets") <(printf '%s\n' "$_expected_commands") | tr '\n' ' ')|missing: $(comm -13 <(printf '%s\n' "$_targets") <(printf '%s\n' "$_expected_commands") | tr '\n' ' ')"
fi

# 13. PowerShell/zsh flag parity for nucleus-utils: the two generators must
#     describe the same flag set, or a flag completes on one platform and not the
#     other. Only utils is pinned -- the other commands' zsh files carry flags the
#     pwsh inventory does not derive, so they are not parity-comparable here.
# WHY: both extractors exit 1 on an empty result; the comparison below is what
# turns that into a failure, so their pipeline status is not reported twice.
_ps_utils_flags="$(sed -n '/^[$]nucleusUtilsFlags = @(/,/^)/p' "$_profile_ps1" | tr -d "'" | grep -oE -- '--[a-z][a-z0-9-]*' | LC_ALL=C sort -u || true)"
_zsh_utils_flags="$(grep -oE -- '--[a-z][a-z0-9-]*' "$_COMPLETIONS_DIR/_nucleus-utils" | LC_ALL=C sort -u || true)"
if [ -n "$_ps_utils_flags" ] && [ "$_ps_utils_flags" = "$_zsh_utils_flags" ]; then
  assert_pass "gen-completions: nucleus-utils flag set agrees across pwsh and zsh"
else
  assert_fail "gen-completions: nucleus-utils pwsh/zsh flag parity" "pwsh-only: $(comm -23 <(printf '%s\n' "$_ps_utils_flags") <(printf '%s\n' "$_zsh_utils_flags") | tr '\n' ' ')|zsh-only: $(comm -13 <(printf '%s\n' "$_ps_utils_flags") <(printf '%s\n' "$_zsh_utils_flags") | tr '\n' ' ')"
fi

# 14. A test run must not touch the tracked completions tree at all. Content
#     equality cannot see this: rewriting a file with identical bytes replaces
#     its inode and mtime, so only metadata shows that the suite wrote there,
#     and a deletion leaves no file for -newer to see, so the manifest captured
#     before the run is diffed as the second half.
_moved_files="$(find src/modules/completions -newer "$_tree_marker" -type f)"
_tree_files_after="$(find src/modules/completions -type f | LC_ALL=C sort)"
_deleted_files="$(comm -23 <(printf '%s\n' "$_tree_files_before") <(printf '%s\n' "$_tree_files_after") | tr '\n' ' ')"
if [ -z "$_moved_files" ] && [ -z "$_deleted_files" ]; then
  assert_pass "gen-completions: suite left the tracked completions tree untouched"
else
  assert_fail "gen-completions: tracked tree untouched" "files rewritten during the run: ${_moved_files:-none}|files deleted during the run: ${_deleted_files:-none}"
fi

# 15. Each hand-coded subcommand list answers to one surface, and --check cannot
#     prove either: it compares the tracked file with the generator, so a label
#     that vanished from both would stay green.
#
#     The zsh table answers to the dispatch in scripts/<cmd>.sh, the set of labels
#     a POSIX user can actually type: a dispatched label the table omits ships
#     silently (nucleus-gc logs shipped that way), and a table entry the dispatch
#     cannot run is dead.
#
#     The PowerShell array answers to the Windows app, not to the POSIX dispatch:
#     a ValidateSet on the entry-point parameter of scripts/<cmd>.ps1, or the
#     command switch in config.ps1, the one app of the six with no ValidateSet.
#     That is why nucleus-gc all completes on Windows and is correctly absent from
#     the zsh table.

# _dispatch_subcommand_labels <script> <anchor> <first|last>: the arm labels of
# the case block that starts on the anchor line. Only depth-one arm headers count,
# so a case nested in an arm body contributes nothing, and non-word labels (-h,
# --help, *) drop out: a subcommand is a bare word.
_dispatch_subcommand_labels() {
  awk -v anchor="$2" -v which="$3" '
    { lines[NR] = $0; if ($0 == anchor) hits[++total] = NR }
    END {
      if (total == 0) exit 1
      start = (which == "last") ? hits[total] : hits[1]
      depth = 1
      expecting = 1
      for (i = start + 1; i <= NR; i++) {
        line = lines[i]
        if (line ~ /^[[:space:]]*esac([[:space:]]|;|$)/) {
          depth--
          if (depth == 0) exit 0
          continue
        }
        if (line ~ /^[[:space:]]*case[[:space:]].*[[:space:]]in[[:space:]]*$/) {
          depth++
          continue
        }
        if (depth != 1) continue
        if (expecting == 0) {
          if (line ~ /;;[[:space:]]*$/) expecting = 1
          continue
        }
        # A comment or blank line between arms is not an arm header.
        if (line !~ /\)/) continue
        labels = line
        sub(/\).*/, "", labels)
        rest = line
        sub(/^[^)]*\)/, "", rest)
        count = split(labels, alternates, "|")
        for (j = 1; j <= count; j++) {
          gsub(/[[:space:]]/, "", alternates[j])
          if (alternates[j] ~ /^[a-z][a-z0-9-]*$/) print alternates[j]
        }
        # An arm that closes on its own line leaves the next line an arm header.
        expecting = (rest ~ /;;/) ? 1 : 0
      }
    }
  ' "$1"
}

# _completion_subcommand_labels <file>: subcommand labels from spec-driven zsh
# completions (state-dispatched _subcmds arrays) or legacy 1:subcommand:((...)) specs.
_completion_subcommand_labels() {
  if grep -q "1:subcommand:->subcmd" "$1" 2>/dev/null; then
    # WHY: only the first _subcmds array is the top-level surface. Nested harness
    # verbs have their own array later in the same generated file.
    awk '/_subcmds=\(/ { in_list = 1; next } in_list && /^[[:space:]]*\)/ { exit } in_list { print }' "$1" |
      grep -oE "'[a-z][a-z0-9-]*:" |
      sed "s/^'//; s/:$//" |
      LC_ALL=C sort -u
  else
    sed -n "s/^  '1:subcommand:((\(.*\)))'.*/\1/p" "$1" |
      sed -E 's/"[^"]*"//g' |
      tr -s ' ' '\n' |
      sed -E '/^[a-z][a-z0-9-]*$/!d' |
      LC_ALL=C sort -u
  fi
}

# _validate_set_labels <ps1>: the labels of the ValidateSet on the entry-point
# parameter, meaning the first one inside the script's top-level param block. Six
# of the apps declare more than one ValidateSet (gc.ps1:67 and :89, logs.ps1:85
# and :97, svc.ps1:40, :170, :430), so anchoring on the block keeps a nested
# option list from answering for the subcommands. Prefer a canonical
# $ValidActions/$script:ValidActions declaration, then fall back to the
# ValidateSet in the top-level param block.
_validate_set_labels() {
  local _labels
  _labels="$(
    # shellcheck disable=SC2016 # check-suppress:suppression_doc: grep ERE literal dollar for PowerShell variable
    grep -E '(^|[[:space:]])\$([sS]cript:)?ValidActions[[:space:]]*=[[:space:]]*@\(' "$1" |
      head -n 1 |
      grep -oE "@\([^)]+\)" |
      grep -oE "'[^']+'" |
      tr -d "'"
  )"
  if [ -n "$_labels" ]; then
    printf '%s\n' "$_labels"
    return
  fi
  awk '
    { sub(/\r$/, "") }
    !in_block && $0 == "param(" { in_block = 1; next }
    in_block && $0 == ")" { exit }
    in_block && /ValidateSet\(/ { print; exit }
  ' "$1" | grep -oE "'[^']+'" | tr -d "'"
}

# _switch_labels <ps1> <switch line>: the arm labels of a switch statement, for
# the one app that constrains its subcommands with a switch instead.
_switch_labels() {
  awk -v anchor="$2" '
    { sub(/\r$/, "") }
    $0 == anchor { in_switch = 1; next }
    in_switch && /^[[:space:]]*default/ { exit }
    in_switch && /^[[:space:]]*\047[a-z]/ { print; next }
  ' "$1" | grep -oE "'[^']+'" | tr -d "'"
}

# _profile_subcommand_labels <command>: the hand-coded $nucleus<Cmd>Commands
# array profile.ps1 keeps for the PowerShell completer.
_profile_subcommand_labels() {
  local _pascal _variable
  _pascal="$(printf '%s\n' "$1" | awk '{ print toupper(substr($0, 1, 1)) substr($0, 2) }')"
  _variable="nucleus${_pascal}Commands"
  grep -F "\$$_variable = @(" "$_profile_ps1" |
    grep -oE "'[^']+'" |
    tr -d "'"
}

# _subcommand_diff <expected-list> <actual-list> [missing|surplus|both]: print the
# one-sided labels, one per line, in either the first or the second list.
# WHY separate from the row loop: the row loop can only show that today's six
# lists agree, so a comparison that never reports a difference would pass it.
# This function gets its own case, which fails when it reports nothing. The row
# loop asks for one direction at a time so a failure keeps its own wording.
_subcommand_diff() {
  local _mode="${3:-both}" _missing _surplus
  _missing="$(comm -23 <(printf '%s\n' "$1" | LC_ALL=C sort) <(printf '%s\n' "$2" | LC_ALL=C sort))"
  _surplus="$(comm -13 <(printf '%s\n' "$1" | LC_ALL=C sort) <(printf '%s\n' "$2" | LC_ALL=C sort))"
  case "$_mode" in
  missing)
    if [ -n "$_missing" ]; then printf '%s\n' "$_missing"; fi
    ;;
  surplus)
    if [ -n "$_surplus" ]; then printf '%s\n' "$_surplus"; fi
    ;;
  both)
    if [ -n "$_missing" ]; then printf '%s\n' "$_missing"; fi
    if [ -n "$_surplus" ]; then printf '%s\n' "$_surplus"; fi
    ;;
  *)
    # WHY: a mistyped direction would otherwise print both blocks and read as a
    # clean comparison of whichever block the caller looked at.
    printf 'unknown direction %s\n' "$_mode" >&2
    return 1
    ;;
  esac
}

_self_test_diff() {
  local _same _truncated _surplus _missing _empty
  _same="$(_subcommand_diff $'a\nb' $'b\na')"
  if [ -z "$_same" ]; then
    assert_pass "diff: identical lists report nothing"
  else
    assert_fail "diff-identical" "reported [${_same//$'\n'/ }]"
  fi
  _truncated="$(_subcommand_diff $'a\nb' $'a\nb\nc')"
  if [ "$_truncated" = "c" ]; then
    assert_pass "diff: a label absent from expected is named"
  else
    assert_fail "diff-truncated" "reported [${_truncated//$'\n'/ }], wanted [c]"
  fi
  _surplus="$(_subcommand_diff $'a\nb' $'a\nb\nc' surplus)"
  if [ "$_surplus" = "c" ]; then
    assert_pass "diff: the surplus direction names the label on its own"
  else
    assert_fail "diff-surplus" "reported [${_surplus//$'\n'/ }], wanted [c]"
  fi
  _missing="$(_subcommand_diff $'a\nb\nc' $'a\nb' missing)"
  if [ "$_missing" = "c" ]; then
    assert_pass "diff: the missing direction names the label on its own"
  else
    assert_fail "diff-missing" "reported [${_missing//$'\n'/ }], wanted [c]"
  fi
  _empty="$(_subcommand_diff '' '')"
  if [ -z "$_empty" ]; then
    assert_pass "diff: two empty lists report nothing (the row loop rejects an empty extraction before comparing)"
  else
    assert_fail "diff-empty" "reported [${_empty//$'\n'/ }]"
  fi
}
_self_test_diff

# Fields: command | script | exact anchor line | which matching block | Windows
# app | its subcommand constraint. The bash anchor is the whole line,
# indentation included, because a trimmed match hits an in-function block first
# (svc line 579, vm line 352), and logs matches three times on the same variable,
# so there its anchor is only right because the selector is last. Heredoc data,
# so each anchor stays the app's own text unquoted.
_subcommand_ok=1
while IFS='|' read -r _cmd _script _anchor _which _ps1 _mechanism; do
  # WHY the empty-list clause below: a dispatch the extractor cannot parse, or a
  # completer whose list moved, would otherwise compare two empty sets and pass,
  # which is the one outcome this case exists to prevent.
  _dispatched="$(_dispatch_subcommand_labels "$_script" "$_anchor" "$_which" | LC_ALL=C sort || true)"
  _completed="$(_completion_subcommand_labels "$_COMPLETIONS_DIR/_nucleus-$_cmd" | LC_ALL=C sort || true)"
  case "$_mechanism" in
  validateset) _in_app="$(_validate_set_labels "$_ps1" | LC_ALL=C sort || true)" ;;
  switch:*) _in_app="$(_switch_labels "$_ps1" "${_mechanism#switch:}" | LC_ALL=C sort || true)" ;;
  *)
    # WHY: the loop body runs in the main shell, so without this arm a mistyped
    # mechanism would silently reuse the previous row's list.
    assert_fail "gen-completions: $_cmd app subcommand list" \
      "unknown mechanism '$_mechanism' for $_ps1"
    _subcommand_ok=0
    continue
    ;;
  esac
  _in_profile="$(_profile_subcommand_labels "$_cmd" | LC_ALL=C sort || true)"
  if [ -z "$_dispatched" ] || [ -z "$_completed" ] || [ -z "$_in_app" ] || [ -z "$_in_profile" ]; then
    assert_fail "gen-completions: $_cmd subcommand lists" \
      "empty extraction -- dispatch: [${_dispatched//$'\n'/ }]|zsh: [${_completed//$'\n'/ }]|app: [${_in_app//$'\n'/ }]|profile.ps1: [${_in_profile//$'\n'/ }]"
    _subcommand_ok=0
    continue
  fi
  _zsh_missing="$(_subcommand_diff "$_dispatched" "$_completed" missing | tr '\n' ' ')"
  _zsh_stale="$(_subcommand_diff "$_dispatched" "$_completed" surplus | tr '\n' ' ')"
  if [ -n "$_zsh_missing" ] || [ -n "$_zsh_stale" ]; then
    assert_fail "gen-completions: $_cmd zsh completion subcommands" \
      "missing: ${_zsh_missing:-none}|not dispatched: ${_zsh_stale:-none}"
    _subcommand_ok=0
  fi
  _profile_missing="$(_subcommand_diff "$_in_app" "$_in_profile" missing | tr '\n' ' ')"
  _profile_stale="$(_subcommand_diff "$_in_app" "$_in_profile" surplus | tr '\n' ' ')"
  if [ -n "$_profile_missing" ] || [ -n "$_profile_stale" ]; then
    assert_fail "gen-completions: $_cmd profile.ps1 completer subcommands" \
      "missing: ${_profile_missing:-none}|not in $_ps1: ${_profile_stale:-none}"
    _subcommand_ok=0
  fi
done <<'SUBCOMMAND_SOURCES'
vm|scripts/vm.sh|case "$action" in|first|scripts/vm.ps1|validateset
SUBCOMMAND_SOURCES
if [ "$_subcommand_ok" -eq 1 ]; then
  assert_pass "gen-completions: the hand-coded subcommand lists match their zsh and PowerShell sources"
fi

# utils is a ported Python command, so its dispatch lives in the CLI spec rather
# than in a shell dispatch. Compare the spec, the generated zsh completion, and
# the PowerShell completer list the profile keeps by hand.
_utils_spec="$(jq -r '.apps[] | select(.name == "utils") | .subcommands[].name' "$REPO_ROOT/src/modules/completions/nucleus-cli-spec.json" | LC_ALL=C sort)"
_utils_zsh="$(_completion_subcommand_labels "$_COMPLETIONS_DIR/_nucleus-utils" | LC_ALL=C sort)"
_utils_profile="$(_profile_subcommand_labels utils | LC_ALL=C sort)"
if [ -n "$_utils_spec" ] && [ "$_utils_spec" = "$_utils_zsh" ] && [ "$_utils_zsh" = "$_utils_profile" ]; then
  assert_pass "gen-completions: utils subcommand lists match the spec, zsh completion, and profile.ps1"
else
  assert_fail "gen-completions: utils subcommand lists" \
    "spec: [${_utils_spec//$'\n'/ }]|zsh: [${_utils_zsh//$'\n'/ }]|profile.ps1: [${_utils_profile//$'\n'/ }]"
fi

# config is a ported Python command too, so its dispatch also lives in the CLI
# spec. Its PowerShell twin has no ValidateSet, so compare the spec, the
# generated zsh completion, and the profile.ps1 completer list, which the
# shell-dispatch row used to check.
_config_spec="$(jq -r '.apps[] | select(.name == "config") | .subcommands[].name' "$REPO_ROOT/src/modules/completions/nucleus-cli-spec.json" | LC_ALL=C sort)"
_config_zsh="$(_completion_subcommand_labels "$_COMPLETIONS_DIR/_nucleus-config" | LC_ALL=C sort)"
_config_profile="$(_profile_subcommand_labels config | LC_ALL=C sort)"
if [ -n "$_config_spec" ] && [ "$_config_spec" = "$_config_zsh" ] && [ "$_config_zsh" = "$_config_profile" ]; then
  assert_pass "gen-completions: config subcommand lists match the spec, zsh completion, and profile.ps1"
else
  assert_fail "gen-completions: config subcommand lists" \
    "spec: [${_config_spec//$'\n'/ }]|zsh: [${_config_zsh//$'\n'/ }]|profile.ps1: [${_config_profile//$'\n'/ }]"
fi

# gc is a ported Python command too, so its dispatch also lives in the CLI spec.
# Compare the spec, the generated zsh completion, the profile.ps1 completer list,
# and gc.ps1's own ValidateSet, which the shell-dispatch row used to check.
_gc_spec="$(jq -r '.apps[] | select(.name == "gc") | .subcommands[].name' "$REPO_ROOT/src/modules/completions/nucleus-cli-spec.json" | LC_ALL=C sort)"
_gc_zsh="$(_completion_subcommand_labels "$_COMPLETIONS_DIR/_nucleus-gc" | LC_ALL=C sort)"
_gc_profile="$(_profile_subcommand_labels gc | LC_ALL=C sort)"
_gc_app="$(_validate_set_labels scripts/gc.ps1 | LC_ALL=C sort)"
if [ -n "$_gc_spec" ] && [ "$_gc_spec" = "$_gc_zsh" ] && [ "$_gc_zsh" = "$_gc_profile" ] && [ "$_gc_profile" = "$_gc_app" ]; then
  assert_pass "gen-completions: gc subcommand lists match the spec, zsh completion, profile.ps1, and gc.ps1"
else
  assert_fail "gen-completions: gc subcommand lists" \
    "spec: [${_gc_spec//$'\n'/ }]|zsh: [${_gc_zsh//$'\n'/ }]|profile.ps1: [${_gc_profile//$'\n'/ }]|gc.ps1: [${_gc_app//$'\n'/ }]"
fi

# svc is a ported Python command too, so its dispatch also lives in the CLI
# spec. Compare the spec, the generated zsh completion, the profile.ps1
# completer list, and svc.ps1's own ValidateSet, which the shell-dispatch row
# used to check.
_svc_spec="$(jq -r '.apps[] | select(.name == "svc") | .subcommands[].name' "$REPO_ROOT/src/modules/completions/nucleus-cli-spec.json" | LC_ALL=C sort)"
_svc_zsh="$(_completion_subcommand_labels "$_COMPLETIONS_DIR/_nucleus-svc" | LC_ALL=C sort)"
_svc_profile="$(_profile_subcommand_labels svc | LC_ALL=C sort)"
_svc_app="$(_validate_set_labels scripts/svc.ps1 | LC_ALL=C sort)"
if [ -n "$_svc_spec" ] && [ "$_svc_spec" = "$_svc_zsh" ] && [ "$_svc_zsh" = "$_svc_profile" ] && [ "$_svc_profile" = "$_svc_app" ]; then
  assert_pass "gen-completions: svc subcommand lists match the spec, zsh completion, profile.ps1, and svc.ps1"
else
  assert_fail "gen-completions: svc subcommand lists" \
    "spec: [${_svc_spec//$'\n'/ }]|zsh: [${_svc_zsh//$'\n'/ }]|profile.ps1: [${_svc_profile//$'\n'/ }]|svc.ps1: [${_svc_app//$'\n'/ }]"
fi

# logs is a ported Python command too, so its dispatch also lives in the CLI
# spec. Compare the spec, the generated zsh completion, the profile.ps1
# completer list, and logs.ps1's own $ValidActions, which the shell-dispatch row
# used to check.
_logs_spec="$(jq -r '.apps[] | select(.name == "logs") | .subcommands[].name' "$REPO_ROOT/src/modules/completions/nucleus-cli-spec.json" | LC_ALL=C sort)"
_logs_zsh="$(_completion_subcommand_labels "$_COMPLETIONS_DIR/_nucleus-logs" | LC_ALL=C sort)"
_logs_profile="$(_profile_subcommand_labels logs | LC_ALL=C sort)"
_logs_app="$(_validate_set_labels scripts/logs.ps1 | LC_ALL=C sort)"
if [ -n "$_logs_spec" ] && [ "$_logs_spec" = "$_logs_zsh" ] && [ "$_logs_zsh" = "$_logs_profile" ] && [ "$_logs_profile" = "$_logs_app" ]; then
  assert_pass "gen-completions: logs subcommand lists match the spec, zsh completion, profile.ps1, and logs.ps1"
else
  assert_fail "gen-completions: logs subcommand lists" \
    "spec: [${_logs_spec//$'\n'/ }]|zsh: [${_logs_zsh//$'\n'/ }]|profile.ps1: [${_logs_profile//$'\n'/ }]|logs.ps1: [${_logs_app//$'\n'/ }]"
fi

# 15b. E2: every schema valueSource token has a generator arm (representative coverage).
_prov_repo="$(mktemp -d)"
mkdir -p "$_prov_repo/src/modules/completions" "$_prov_repo/scripts"
for _cmd in "${_NUCLEUS_COMMANDS[@]}"; do
  case "$_cmd" in
  camilladsp-heartbeat) _stub_dir="$_prov_repo/src/scripts/services" ;;
  *) _stub_dir="$_prov_repo/scripts" ;;
  esac
  mkdir -p "$_stub_dir"
  # shellcheck disable=SC2016 # reason: stub script body is written literally; ${1:-} must not expand here.
  printf '#!/usr/bin/env bash\ncase "${1:-}" in --help) echo "usage: nucleus-%s";; esac\n' "$_cmd" >"$_stub_dir/$_cmd.sh"
  chmod +x "$_stub_dir/$_cmd.sh"
done
# shellcheck disable=SC2016 # reason: stub script body is written literally; ${1:-} must not expand here.
printf '#!/usr/bin/env bash\ncase "${1:-}" in --help) echo "usage: nucleus-prov";; esac\n' >"$_prov_repo/scripts/prov.sh"
chmod +x "$_prov_repo/scripts/prov.sh"
cat >"$_prov_repo/src/modules/completions/nucleus-apps.json" <<'JSON'
{"$schema":"./nucleus-apps.schema.json","commands":["prov"]}
JSON
cat >"$_prov_repo/src/modules/completions/nucleus-cli-spec.json" <<'JSON'
{
  "$schema": "./nucleus-cli-spec.schema.json",
  "apps": [{
    "name": "prov",
    "summary": "Provider coverage fixture.",
    "globalFlags": [],
    "subcommands": [
      {
        "name": "lockfile",
        "flags": [
          {"long":"--sections","takesValue":true,"valueType":"string","valueSource":"sections","description":"s"},
          {"long":"--steps","takesValue":true,"valueType":"string","valueSource":"steps","description":"s"},
          {"long":"--vm","takesValue":true,"valueType":"string","valueSource":"vm-ids","description":"s"},
          {"long":"--log","takesValue":true,"valueType":"string","valueSource":"log-names","description":"s"},
          {"long":"--config","takesValue":true,"valueType":"string","valueSource":"config-keys","description":"s"},
          {"long":"--replica","takesValue":true,"valueType":"string","valueSource":"replicas","description":"s"},
          {"long":"--profile","takesValue":true,"valueType":"string","valueSource":"profiles","description":"s"},
          {"long":"--verdict","takesValue":true,"valueType":"enum","valueSource":"verdicts","choices":["ok","bad"],"description":"s"}
        ],
        "positionals": [
          {"name":"svc","valueSource":"services","description":"s"},
          {"name":"endpoint","valueSource":"endpoints","description":"s"}
        ],
        "description": "provider fixture"
      }
    ]
  }]
}
JSON
_prov_rc=0
NUCLEUS_REPO_ROOT="$_prov_repo" NUCLEUS_COMPLETIONS_COMMANDS="prov" bash "$_gen_script" >/dev/null 2>&1 || _prov_rc=$?
_prov_file="$_prov_repo/src/modules/completions/zsh/_nucleus-prov"
_prov_ok=1
if [ "$_prov_rc" -ne 0 ] || [ ! -f "$_prov_file" ]; then
  assert_fail "gen-completions: schema valueSource generator arms" "generator failed rc=$_prov_rc"
  _prov_ok=0
else
  # sections
  grep -qF -- "->sections" "$_prov_file" && grep -qF "nucleus-prov lockfile --list-sections" "$_prov_file" || _prov_ok=0
  # steps
  grep -qF -- "->steps" "$_prov_file" && grep -qF "nucleus-prov --list-steps" "$_prov_file" || _prov_ok=0
  # vm-ids
  grep -qF -- "->vm_ids" "$_prov_file" && grep -qF "nucleus-prov list --json" "$_prov_file" || _prov_ok=0
  # log-names
  grep -qF -- "->log_names" "$_prov_file" && grep -qF "nucleus-logs --list-logs" "$_prov_file" || _prov_ok=0
  # config-keys
  grep -qF -- "->config_keys" "$_prov_file" && grep -qF "nucleus-prov list --json" "$_prov_file" || _prov_ok=0
  # replicas
  grep -qF -- "->replicas" "$_prov_file" && grep -qF "nucleus-prov --list-replicas" "$_prov_file" || _prov_ok=0
  # profiles (dynamic, no choices)
  grep -qF -- "->profiles" "$_prov_file" && grep -qF "_call_program 'profiles'" "$_prov_file" || _prov_ok=0
  # verdicts (choices)
  grep -qF "(ok bad)" "$_prov_file" || _prov_ok=0
  # services (glue)
  grep -qF "_nucleus_svc_services" "$_prov_file" || _prov_ok=0
  # endpoints (positional state)
  grep -qF -- "->endpoints" "$_prov_file" && grep -qF "nucleus-prov endpoint --list-endpoints" "$_prov_file" || _prov_ok=0
  # shellcheck disable=SC2016 # reason: zsh -n stderr is not needed; exit code decides.
  if ! zsh -n "$_prov_file" 2>/dev/null; then _prov_ok=0; fi
fi
if [ "$_prov_ok" -eq 1 ]; then
  assert_pass "gen-completions: schema valueSource tokens have generator arms"
else
  assert_fail "gen-completions: schema valueSource generator arms" "one or more provider arms missing or invalid"
fi
rm -rf "$_prov_repo"

# 16. A temporary 15th mkNucleusApps-derived command must make freshness fail
#     naming the missing completion, so new registry entries cannot ship without
#     generated zsh coverage.
_extra_repo="$(mktemp -d)"
mkdir -p "$_extra_repo/src/modules/completions" "$_extra_repo/scripts" "$_extra_repo/src/scripts/services"
cp -R "$REPO_ROOT/src/modules/completions/zsh" "$_extra_repo/src/modules/completions/zsh"
for _cmd in "${_NUCLEUS_COMMANDS[@]}"; do
  case "$_cmd" in
  camilladsp-heartbeat)
    cat >"$_extra_repo/src/scripts/services/camilladsp-heartbeat.sh" <<EOF
#!/usr/bin/env bash
case "\${1:-}" in --help) echo "usage: nucleus-${_cmd}";; esac
EOF
    chmod +x "$_extra_repo/src/scripts/services/camilladsp-heartbeat.sh"
    ;;
  *)
    cat >"$_extra_repo/scripts/${_cmd}.sh" <<EOF
#!/usr/bin/env bash
case "\${1:-}" in --help) echo "usage: nucleus-${_cmd}";; esac
EOF
    chmod +x "$_extra_repo/scripts/${_cmd}.sh"
    ;;
  esac
done
cat >"$_extra_repo/scripts/zzz-extra-command.sh" <<'EOF'
#!/usr/bin/env bash
case "${1:-}" in --help) echo "usage: nucleus-zzz-extra-command";; esac
EOF
chmod +x "$_extra_repo/scripts/zzz-extra-command.sh"
_extra_list=""
for _cmd in "${_NUCLEUS_COMMANDS[@]}"; do _extra_list="${_extra_list}${_cmd}"$'\n'; done
_extra_list="${_extra_list}zzz-extra-command"
_extra_out=""
_extra_rc=0
_extra_out="$(NUCLEUS_REPO_ROOT="$_extra_repo" NUCLEUS_COMPLETIONS_COMMANDS="$_extra_list" bash "$_gen_script" --check 2>&1)" || _extra_rc=$?
if [ "$_extra_rc" -ne 0 ] && printf '%s\n' "$_extra_out" | grep -q '_nucleus-zzz-extra-command'; then
  assert_pass "gen-completions: a 15th derived command makes the suite fail naming it"
else
  assert_fail "gen-completions: 15th derived command detection" "rc=$_extra_rc output=${_extra_out//$'\n'/ | }"
fi
rm -rf "$_extra_repo"

# 17. Platform-scoped flags: a flag annotated ["posix"] is absent from the pwsh
#     inventory and present in the zsh one; passing it on Windows errors, and on
#     POSIX a windows-only flag errors (same mechanism).
_platform_repo="$(mktemp -d)"
mkdir -p "$_platform_repo/src/modules/completions" "$_platform_repo/src/scripts/shell" "$_platform_repo/scripts"
cat >"$_platform_repo/src/modules/completions/nucleus-apps.json" <<'JSON'
{"$schema":"./nucleus-apps.schema.json","commands":["demo"]}
JSON
cat >"$_platform_repo/src/modules/completions/nucleus-cli-spec.json" <<'JSON'
{
  "$schema": "./nucleus-cli-spec.schema.json",
  "apps": [
    {
      "name": "demo",
      "summary": "Platform fixture.",
      "globalFlags": [
        {"long":"--help","takesValue":false,"short":"-h","description":"Show usage"},
        {"long":"--posix-only","takesValue":false,"platforms":["posix"],"description":"POSIX only flag"},
        {"long":"--windows-only","takesValue":false,"platforms":["windows"],"description":"Windows only flag"},
        {"long":"--both","takesValue":false,"description":"Both platforms"}
      ],
      "subcommands": []
    }
  ]
}
JSON
cat >"$_platform_repo/scripts/demo.sh" <<'EOF'
#!/usr/bin/env bash
case "${1:-}" in --help) echo "usage: nucleus-demo [--help] [--posix-only] [--both]";; esac
EOF
chmod +x "$_platform_repo/scripts/demo.sh"
cat >"$_platform_repo/src/scripts/shell/profile.ps1" <<'EOF'
# --- BEGIN GENERATED completer flag inventory ---
# --- END GENERATED ---
EOF

_platform_zsh_rc=0
NUCLEUS_REPO_ROOT="$_platform_repo" NUCLEUS_COMPLETIONS_COMMANDS="demo" bash "$_gen_script" >/dev/null 2>&1 || _platform_zsh_rc=$?
_platform_zsh="$_platform_repo/src/modules/completions/zsh/_nucleus-demo"
if [ "$_platform_zsh_rc" -eq 0 ] && [ -f "$_platform_zsh" ] &&
  grep -qF -- '--posix-only' "$_platform_zsh" &&
  ! grep -qF -- '--windows-only' "$_platform_zsh" &&
  grep -qF -- '--both' "$_platform_zsh"; then
  assert_pass "gen-completions: posix-only flag present in zsh, windows-only absent"
else
  assert_fail "gen-completions: posix-only flag present in zsh, windows-only absent" "rc=$_platform_zsh_rc posix=$(grep -cF -- '--posix-only' "$_platform_zsh" 2>/dev/null || echo 0) windows=$(grep -cF -- '--windows-only' "$_platform_zsh" 2>/dev/null || echo 0)"
fi

_platform_pwsh_rc=0
NUCLEUS_REPO_ROOT="$_platform_repo" pwsh -NoLogo -NoProfile -NonInteractive -File "$REPO_ROOT/$_ps_gen_script" >/dev/null 2>&1 || _platform_pwsh_rc=$?
_platform_profile="$_platform_repo/src/scripts/shell/profile.ps1"
if [ "$_platform_pwsh_rc" -eq 0 ] &&
  ! grep -qF -- '--posix-only' "$_platform_profile" &&
  grep -qF -- '--windows-only' "$_platform_profile" &&
  grep -qF -- '--both' "$_platform_profile"; then
  assert_pass "gen-completions: posix-only flag absent from pwsh inventory, windows-only present"
else
  assert_fail "gen-completions: posix-only flag absent from pwsh inventory, windows-only present" "rc=$_platform_pwsh_rc posix=$(grep -cF -- '--posix-only' "$_platform_profile" 2>/dev/null || echo 0) windows=$(grep -cF -- '--windows-only' "$_platform_profile" 2>/dev/null || echo 0)"
fi

_platform_cmd="$_platform_repo/scripts/demo.ps1"
cat >"$_platform_cmd" <<'PWSH'
[CmdletBinding()]
param(
  [switch]$Help,
  [switch]$PosixOnly,
  [switch]$WindowsOnly,
  [switch]$Both,
  [Parameter(ValueFromRemainingArguments)][string[]]$RemainingArgs
)
. (Join-Path $PSScriptRoot '../src/scripts/lib/nucleus-cli-flags.ps1')
$leftover = @(Resolve-NucleusArgument -Arguments $RemainingArgs -CommandPath $PSCommandPath -CommandName 'demo')
if ($leftover.Count -gt 0) { throw "leftover: $($leftover -join ',')" }
if ($PosixOnly) { Write-Output 'POSIX-ONLY' }
if ($WindowsOnly) { Write-Output 'WINDOWS-ONLY' }
if ($Both) { Write-Output 'BOTH' }
PWSH
# The fixture demo.ps1 dotsources the real lib by relative path from the fixture;
# create that path.
mkdir -p "$_platform_repo/src/scripts/lib"
cp "$REPO_ROOT/src/scripts/lib/nucleus-cli-flags.ps1" "$_platform_repo/src/scripts/lib/nucleus-cli-flags.ps1"

# shellcheck disable=SC2016 # check-suppress:suppression_doc: pwsh variable, not bash expansion
_platform_is_windows="$(pwsh -NoLogo -NoProfile -NonInteractive -Command 'if ($IsWindows) { "1" } else { "0" }' | tr -d '\r')"
if [ "$_platform_is_windows" = "1" ]; then
  _platform_reject_out=""
  _platform_reject_rc=0
  _platform_reject_out="$(NUCLEUS_REPO_ROOT="$_platform_repo" pwsh -NoLogo -NoProfile -NonInteractive -File "$_platform_cmd" --posix-only 2>&1)" || _platform_reject_rc=$?
  if [ "$_platform_reject_rc" -ne 0 ] && printf '%s\n' "$_platform_reject_out" | grep -qF -- '--posix-only' && printf '%s\n' "$_platform_reject_out" | grep -q 'windows' && printf '%s\n' "$_platform_reject_out" | grep -q 'posix'; then
    assert_pass "Resolve-NucleusArgument: posix-only flag rejected on Windows naming flag and host"
  else
    assert_fail "Resolve-NucleusArgument: posix-only flag rejected on Windows naming flag and host" "rc=$_platform_reject_rc output=${_platform_reject_out//$'\n'/ | }"
  fi
else
  _platform_reject_out=""
  _platform_reject_rc=0
  _platform_reject_out="$(NUCLEUS_REPO_ROOT="$_platform_repo" pwsh -NoLogo -NoProfile -NonInteractive -File "$_platform_cmd" --windows-only 2>&1)" || _platform_reject_rc=$?
  if [ "$_platform_reject_rc" -ne 0 ] && printf '%s\n' "$_platform_reject_out" | grep -qF -- '--windows-only' && printf '%s\n' "$_platform_reject_out" | grep -q 'posix' && printf '%s\n' "$_platform_reject_out" | grep -q 'windows'; then
    assert_pass "Resolve-NucleusArgument: windows-only flag rejected on POSIX naming flag and host"
  else
    assert_fail "Resolve-NucleusArgument: windows-only flag rejected on POSIX naming flag and host" "rc=$_platform_reject_rc output=${_platform_reject_out//$'\n'/ | }"
  fi
  # Brief asks for "passing it on Windows errors"; on POSIX verify posix-only is accepted.
  _platform_accept_out=""
  _platform_accept_rc=0
  _platform_accept_out="$(NUCLEUS_REPO_ROOT="$_platform_repo" pwsh -NoLogo -NoProfile -NonInteractive -File "$_platform_cmd" --posix-only 2>&1)" || _platform_accept_rc=$?
  if [ "$_platform_accept_rc" -eq 0 ] && printf '%s\n' "$_platform_accept_out" | grep -qF 'POSIX-ONLY'; then
    assert_pass "Resolve-NucleusArgument: posix-only flag accepted on POSIX"
  else
    assert_fail "Resolve-NucleusArgument: posix-only flag accepted on POSIX" "rc=$_platform_accept_rc output=${_platform_accept_out//$'\n'/ | }"
  fi
fi

rm -rf "$_platform_repo"

finish_tests
