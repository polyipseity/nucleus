#!/usr/bin/env bash
# scripts/bootstrap.env is the exact, bidirectional bootstrap set split into
# two platform families (POSIX, Windows). Membership is parsed once, by
# nucleus_bootstrap.versions, and the flake derives its package lists from the
# same file. The four conditions for these structural assertions: (1) the two
# installers are handovers, so they carry no list of their own, (2) the file
# matches anchor to section markers, key syntax and declared tool lists, (3)
# every failure names the tool that disagrees, and (4) the three readers are
# compared here against the tracked file, while the unit tests cover each flow
# with fixtures. A nix eval failure is reported once and never replaced by a
# literal read of the flake.
set -euo pipefail

SCRIPT_DIR="$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd -P)"
REPO_ROOT="$(CDPATH='' cd -- "$SCRIPT_DIR/../.." && pwd -P)"
readonly SCRIPT_DIR REPO_ROOT
# shellcheck source=./test-lib.sh
. "$SCRIPT_DIR/test-lib.sh"
ensure_safe_rm_env

require_command nix "bootstrap-deps parity tests require nix to read the declared attrs"
require_command jq "bootstrap-deps parity tests require jq to read nix eval output"
require_command awk "bootstrap-deps parity tests require awk to parse the env sections"
require_command python3 "bootstrap-deps parity tests require python3 to read the env file as nucleus_bootstrap does"

ENV_FILE="$REPO_ROOT/scripts/bootstrap.env"
POSIX_INSTALLER="$REPO_ROOT/scripts/bootstrap.sh"
PS_INSTALLER="$REPO_ROOT/scripts/bootstrap.ps1"
CORE="$REPO_ROOT/src/modules/core.nix"
SPEC="$REPO_ROOT/src/modules/completions/nucleus-cli-spec.json"
CI="$REPO_ROOT/.github/workflows/ci.yml"

MARKER_POSIX_PROVISION='# --- PROVISION: POSIX -----------------------------------------------------'
MARKER_POSIX_CHECK='# --- CHECK-ONLY: POSIX ----------------------------------------------------'
MARKER_WINDOWS_PROVISION='# --- PROVISION: WINDOWS ---------------------------------------------------'
MARKER_WINDOWS_CHECK='# --- CHECK-ONLY: WINDOWS --------------------------------------------------'

POSIX_PROVISION_TOOLS='bun gnupg libnotify packer sops ssh-to-age treefmt uv'
POSIX_CHECK_TOOLS='actionlint check-jsonschema pinact shfmt taplo yamllint yq zizmor'
WINDOWS_PROVISION_TOOLS='7zip bun dsc gnupg packer sops ssh-to-age treefmt uv'
WINDOWS_CHECK_TOOLS='actionlint check-jsonschema pinact shfmt taplo yamllint yq zizmor'

tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
mkdir -p "$tmp/empty-home"

section 1 "one env file with four non-empty, family-scoped sections"

for _marker in "$MARKER_POSIX_PROVISION" "$MARKER_POSIX_CHECK" "$MARKER_WINDOWS_PROVISION" "$MARKER_WINDOWS_CHECK"; do
  if grep -Fxq -- "$_marker" "$ENV_FILE"; then
    assert_pass "env file declares section marker: $_marker"
  else
    assert_fail "env file declares section marker: $_marker" "missing exact marker in $ENV_FILE"
  fi
done

extract_section() { # <marker>
  awk -v start="$1" '
    $0 == start { inside = 1; next }
    /^# ---/ { inside = 0 }
    inside && /^[A-Z][A-Z0-9_]*=/ { sub(/=.*/, ""); print }
  ' "$ENV_FILE"
}

posix_provision_keys="$(extract_section "$MARKER_POSIX_PROVISION")"
posix_check_keys="$(extract_section "$MARKER_POSIX_CHECK")"
windows_provision_keys="$(extract_section "$MARKER_WINDOWS_PROVISION")"
windows_check_keys="$(extract_section "$MARKER_WINDOWS_CHECK")"

for _family in posix windows; do
  for _kind in provision check; do
    _keys_var="${_family}_${_kind}_keys"
    if [ -n "${!_keys_var}" ]; then
      assert_pass "$_family $_kind section contains keys"
    else
      assert_fail "$_family $_kind section contains keys" "no keys found in $_family $_kind section"
    fi
  done
done

outside_keys="$(awk '
  /^# ---/ { in_section = 1; next }
  /^[A-Z][A-Z0-9_]*=/ && !in_section { sub(/=.*/, ""); print }
' "$ENV_FILE")"
if [ -z "$outside_keys" ]; then
  assert_pass "no env key sits outside a section marker"
else
  assert_fail "no env key sits outside a section marker" "$(printf '%s\n' "$outside_keys" | tr '\n' ' ')"
fi

_dup_key_conflicts=''
_all_section_keys="$(printf '%s\n' "$posix_provision_keys" "$posix_check_keys" "$windows_provision_keys" "$windows_check_keys")"
while IFS= read -r _key; do
  [ -n "$_key" ] || continue
  _in_posix=false _in_windows=false
  printf '%s\n' "$posix_provision_keys" "$posix_check_keys" | grep -qx -- "$_key" && _in_posix=true
  printf '%s\n' "$windows_provision_keys" "$windows_check_keys" | grep -qx -- "$_key" && _in_windows=true
  if [ "$_in_posix" = true ] && [ "$_in_windows" = true ]; then
    _values="$(grep -F -- "${_key}=" "$ENV_FILE" | sed "s/^${_key}=//" | LC_ALL=C sort -u)"
    _nvals="$(printf '%s\n' "$_values" | wc -l | tr -d ' ')"
    if [ "$_nvals" -gt 1 ]; then
      _dup_key_conflicts="${_dup_key_conflicts} ${_key}"
    fi
  fi
done <<EOF_KEYS
$(printf '%s\n' "$_all_section_keys" | LC_ALL=C sort -u)
EOF_KEYS
if [ -z "$_dup_key_conflicts" ]; then
  assert_pass "duplicated keys across families have identical values"
else
  assert_fail "duplicated keys across families have identical values" "conflicting:${_dup_key_conflicts}"
fi

key_tool() { # <KEY> -> tool slug
  local _key="${1#NUCLEUS_}"
  case "$_key" in
  *_INSTALLER_DATE) _key="${_key%_INSTALLER_DATE}" ;;
  *_INSTALLER_SHA256) _key="${_key%_INSTALLER_SHA256}" ;;
  *_INSTALLER_URL) _key="${_key%_INSTALLER_URL}" ;;
  *_VERSION) _key="${_key%_VERSION}" ;;
  *_SCOPE) _key="${_key%_SCOPE}" ;;
  *_SHA256) _key="${_key%_SHA256}" ;;
  *_URL) _key="${_key%_URL}" ;;
  esac
  printf '%s\n' "$_key" | tr '[:upper:]' '[:lower:]' | tr '_' '-'
}

section_keys_to_tools() { # <keys text>
  printf '%s\n' "$1" | while IFS= read -r _key; do
    [ -n "$_key" ] || continue
    case "$_key" in
    NUCLEUS_NIX_INSTALLER_*) continue ;;
    esac
    key_tool "$_key"
  done | LC_ALL=C sort -u
}

require_section_key() { # <family> <kind> <keys text> <tool>
  local _family="$1" _kind="$2" _keys="$3" _tool="$4" _token
  _token="${_tool^^}"
  _token="${_token//-/_}"
  if printf '%s\n' "$_keys" | grep -Eq "^NUCLEUS_.*${_token}" >/dev/null; then
    assert_pass "$_family $_kind section declares $_tool"
  else
    assert_fail "$_family $_kind section declares $_tool" "no $_family $_kind key names $_tool"
  fi
}

for _tool in $POSIX_PROVISION_TOOLS; do
  require_section_key "posix" "provision" "$posix_provision_keys" "$_tool"
done
for _tool in $POSIX_CHECK_TOOLS; do
  require_section_key "posix" "check" "$posix_check_keys" "$_tool"
done
for _tool in $WINDOWS_PROVISION_TOOLS; do
  require_section_key "windows" "provision" "$windows_provision_keys" "$_tool"
done
for _tool in $WINDOWS_CHECK_TOOLS; do
  require_section_key "windows" "check" "$windows_check_keys" "$_tool"
done

if printf '%s\n' "$posix_provision_keys" | grep -Eq '^NUCLEUS_NIX_INSTALLER_SHA256$' &&
  printf '%s\n' "$posix_provision_keys" | grep -Eq '^NUCLEUS_NIX_INSTALLER_URL$'; then
  assert_pass "POSIX provision declares Nix installer keys"
else
  assert_fail "POSIX provision declares Nix installer keys" "missing NUCLEUS_NIX_INSTALLER_SHA256 or NUCLEUS_NIX_INSTALLER_URL"
fi
if printf '%s\n' "$windows_provision_keys" | grep -Eq '^NUCLEUS_NIX_INSTALLER_'; then
  assert_fail "Windows provision has no Nix installer keys" "$(printf '%s\n' "$windows_provision_keys" | grep '^NUCLEUS_NIX_INSTALLER_' | tr '\n' ' ')"
else
  assert_pass "Windows provision has no Nix installer keys"
fi
_windows_provision_tools="$(section_keys_to_tools "$windows_provision_keys")"
if printf '%s\n' "$_windows_provision_tools" | grep -qx 'nix'; then
  assert_fail "Windows tool list shows no nix" "derived Windows provision tools contain nix"
else
  assert_pass "Windows tool list shows no nix"
fi
if printf '%s\n' "$windows_provision_keys" | grep -Eq '^NUCLEUS_LIBNOTIFY_'; then
  assert_fail "Windows provision has no libnotify keys" "$(printf '%s\n' "$windows_provision_keys" | grep '^NUCLEUS_LIBNOTIFY_' | tr '\n' ' ')"
else
  assert_pass "Windows provision has no libnotify keys"
fi

section 2 "flake tool lists and env keys are bidirectionally equal"

nix_tools() { # <passthru attr> <system>
  local _attr="$1" _system="$2" _out
  if ! nix --option warn-dirty false eval --json "./src#packages.$_system.$_attr.passthru.toolNames" \
    >"$tmp/nix-eval.json" 2>"$tmp/nix-eval.stderr"; then
    printf 'EVALFAILED: nix eval failed for %s %s; stderr: %s\n' \
      "$_attr" "$_system" "$(cat "$tmp/nix-eval.stderr")"
    return 1
  fi
  if ! _out="$(jq -r '.[]' <"$tmp/nix-eval.json" 2>"$tmp/nix-eval-jq.stderr")"; then
    printf 'EVALFAILED: jq could not parse nix eval output for %s %s; stderr: %s; nix stderr: %s\n' \
      "$_attr" "$_system" "$(cat "$tmp/nix-eval-jq.stderr")" "$(cat "$tmp/nix-eval.stderr")"
    return 1
  fi
  printf '%s\n' "$_out"
}

compare_tool_sets() { # <label> <expected tools text> <actual tools text>
  local _label="$1" _expected="$2" _actual="$3" _missing _extra
  _missing="$(comm -23 <(printf '%s\n' "$_expected") <(printf '%s\n' "$_actual"))"
  _extra="$(comm -13 <(printf '%s\n' "$_expected") <(printf '%s\n' "$_actual"))"
  if [ -z "$_missing" ] && [ -z "$_extra" ]; then
    assert_pass "$_label"
  else
    assert_fail "$_label" "undeclared installs: $(printf '%s' "$_extra" | tr '\n' ' ') | keys with no install: $(printf '%s' "$_missing" | tr '\n' ' ')"
  fi
}

for _system in x86_64-linux aarch64-darwin; do
  for _pair in 'bootstrap-deps:posixProvision' 'bootstrap-check-deps:posixCheck'; do
    _attr="${_pair%%:*}"
    _section="${_pair#*:}"
    _expected="$(section_keys_to_tools "$([ "$_section" = posixProvision ] && printf '%s\n' "$posix_provision_keys" || printf '%s\n' "$posix_check_keys")")"
    if [ "$_system" = aarch64-darwin ] && [ "$_section" = posixProvision ]; then
      _expected="$(printf '%s\n' "$_expected" | grep -vx 'libnotify' || true)"
    fi
    if _actual="$(nix_tools "$_attr" "$_system")"; then
      compare_tool_sets "$_attr $_system matches env $_section keys" "$_expected" "$_actual"
    else
      assert_fail "nix evaluates $_attr $_system tool list" "$(printf '%s\n' "$_actual" | head -c 200)"
    fi
  done
done

if grep -Eq '^NUCLEUS_LIBNOTIFY_SCOPE=linux$' "$ENV_FILE"; then
  assert_pass "libnotify scope key declares linux"
else
  assert_fail "libnotify scope key declares linux" "missing NUCLEUS_LIBNOTIFY_SCOPE=linux in POSIX provision section"
fi
_linux_tools="$(nix_tools bootstrap-deps x86_64-linux 2>/dev/null || true)"
_mac_tools="$(nix_tools bootstrap-deps aarch64-darwin 2>/dev/null || true)"
if printf '%s\n' "$_linux_tools" | grep -qx libnotify && ! printf '%s\n' "$_mac_tools" | grep -qx libnotify; then
  assert_pass "bootstrap-deps mounts libnotify only on Linux"
else
  assert_fail "bootstrap-deps mounts libnotify only on Linux" "linux=[$(printf '%s' "$_linux_tools" | tr '\n' ' ')] mac=[$(printf '%s' "$_mac_tools" | tr '\n' ' ')]"
fi

section 3 "both installers hand over and nucleus_bootstrap parses the same keys"

# Membership is parsed once, by nucleus_bootstrap.versions, so an installer that
# declares a section marker has started a second parser.
for _installer in "$POSIX_INSTALLER" "$PS_INSTALLER"; do
  _hits="$(grep -En '^# --- (PROVISION|CHECK-ONLY): (POSIX|WINDOWS)' "$_installer" || true)"
  if [ -z "$_hits" ]; then
    assert_pass "$(basename "$_installer") carries no section marker"
  else
    assert_fail "$(basename "$_installer") carries no section marker" "$(printf '%s' "$_hits" | tr '\n' ' ')"
  fi
done

if grep -Fq -- 'from nucleus_bootstrap import main' "$POSIX_INSTALLER" &&
  grep -Fq -- 'nucleus bootstrap "$@"' "$POSIX_INSTALLER"; then
  assert_pass "bootstrap.sh hands its whole argument vector to nucleus bootstrap"
else
  assert_fail "bootstrap.sh hands its whole argument vector to nucleus bootstrap" "missing the nucleus_bootstrap entry import or the forwarded vector"
fi
if grep -Fq -- 'from nucleus_bootstrap import main' "$PS_INSTALLER" &&
  grep -Fq -- '@args' "$PS_INSTALLER"; then
  assert_pass "bootstrap.ps1 hands its whole argument vector to nucleus bootstrap"
else
  assert_fail "bootstrap.ps1 hands its whole argument vector to nucleus bootstrap" "missing the nucleus_bootstrap entry import or @args"
fi

# WHY the real file and not a fixture: the unit tests prove the parser against
# samples, so this compares the parser's own read of the tracked file with the
# awk extraction in section 1.
python_section_keys() { # <section>
  python3 -c 'import sys
sys.path.insert(0, sys.argv[1])
from pathlib import Path
from nucleus_bootstrap import versions
for key in versions.load(Path(sys.argv[2])).keys(sys.argv[3]):
    print(key)' "$REPO_ROOT/src" "$ENV_FILE" "$1"
}

for _pair in posixProvision:posix_provision_keys posixCheck:posix_check_keys windowsProvision:windows_provision_keys windowsCheck:windows_check_keys; do
  _section="${_pair%%:*}"
  _var="${_pair#*:}"
  if ! _from_python="$(python_section_keys "$_section")"; then
    assert_fail "nucleus_bootstrap parses $_section" "the load raised on $(basename "$ENV_FILE")"
    continue
  fi
  if [ "$_from_python" = "${!_var}" ]; then
    assert_pass "nucleus_bootstrap parses $_section from $(basename "$ENV_FILE")"
  else
    assert_fail "nucleus_bootstrap parses $_section from $(basename "$ENV_FILE")" "python=[$(printf '%s' "$_from_python" | tr '\n' ' ')] awk=[$(printf '%s' "${!_var}" | tr '\n' ' ')]"
  fi
done

section 4 "host tokens and catalog coverage"

if printf '%s\n' "$posix_provision_keys" "$posix_check_keys" "$windows_provision_keys" "$windows_check_keys" | grep -v '^NUCLEUS_LIBNOTIFY_SCOPE=linux$' | grep -Eqi 'MACOS|LINUX|WINDOWS|DARWIN'; then
  assert_fail "no key carries a host token" "$(printf '%s\n' "$posix_provision_keys" "$posix_check_keys" "$windows_provision_keys" "$windows_check_keys" | grep -Ei 'MACOS|LINUX|WINDOWS|DARWIN' | tr '\n' ' ')"
else
  assert_pass "no key carries a host token"
fi

for _tool in $(printf '%s\n' "$posix_provision_keys" "$posix_check_keys" "$windows_provision_keys" "$windows_check_keys" | while IFS= read -r _key; do
  case "$_key" in NUCLEUS_NIX_INSTALLER_*) continue ;; esac
  key_tool "$_key"
done | LC_ALL=C sort -u); do
  _core_tool="$_tool"
  if [ "$_tool" = yq ]; then
    _core_tool='yq-go'
  fi
  if grep -Eq "^    (\"$_core_tool\"|$_core_tool) = \{" "$CORE"; then
    assert_pass "core.nix declares $_tool"
  else
    assert_fail "core.nix declares $_tool" "no managedPackages entry for $_core_tool"
  fi
done

section 5 "the opt-in flag reaches every declared surface"

# The parser and its default-off value are covered by tests/nucleus_bootstrap/
# test_cli.py; this section proves the three surfaces the flag crosses.
if grep -Fq -- '"--with-check-deps"' "$SPEC"; then
  assert_pass "CLI spec declares --with-check-deps"
else
  assert_fail "CLI spec declares --with-check-deps" "missing from $SPEC"
fi
if grep -Fq -- '--with-check-deps' "$CI" && grep -Fq -- '-WithCheckDeps' "$CI"; then
  assert_pass "CI opts in to check-only deps on both hosts"
else
  assert_fail "CI opts in to check-only deps on both hosts" "missing flag in bootstrap steps"
fi
if python3 -c 'import sys; sys.path.insert(0, sys.argv[1]); from nucleus_check.completions.generate import main; raise SystemExit(main(tuple(sys.argv[2:])))' "$REPO_ROOT/src" --check >"$tmp/completions.out" 2>&1; then
  assert_pass "generated completions and profile flag inventory match the CLI spec"
else
  assert_fail "generated completions and profile flag inventory match the CLI spec" "$(head -c 200 "$tmp/completions.out")"
fi

section 6 "bootstrap.sh forwards the whole argument vector to nucleus bootstrap"

# WHY a PATH built from nothing but this bin: the script prefers the first
# python >= 3.14 it finds and only then falls back to uv, so a PATH that also
# carries /usr/bin lets the host decide which route runs. On a distro whose
# system python is 3.14 (ubuntu-latest runs the 26.04 image, Python 3.14.4) the
# script took its interpreter handover instead, and this suite ran the real
# provisioning flow with no stand-in at all: no trace, and the installer child's
# exit status with its output dropped. The bins below hold the uv recorder and
# the two tools the script needs to reach it, and nothing else, so the uv route
# is the only one any host can take.
stub_forward() { # <fake bin> <trace> <bootstrap args...>
  local _bin="$1" _trace="$2"
  shift 2
  mkdir -p "$_bin"
  ln -sf "$(command -v bash)" "$_bin/bash"
  ln -sf "$(command -v dirname)" "$_bin/dirname"
  cat >"$_bin/uv" <<'STUB'
#!/usr/bin/env bash
printf '%s\n' "$*" >>"$NUCLEUS_TEST_BOOTSTRAP_TRACE"
STUB
  chmod +x "$_bin/uv"
  env -u NUCLEUS_BOOTSTRAP_CHECK_DEPS \
    HOME="$tmp/empty-home" \
    NUCLEUS_REPO_ROOT="$REPO_ROOT" \
    NUCLEUS_TEST_BOOTSTRAP_TRACE="$_trace" \
    PATH="$_bin" \
    bash "$POSIX_INSTALLER" "$@"
}

expect_handover() { # <label> <trace> <expected trailing argv>
  local _label="$1" _trace="$2" _trailer="$3"
  if grep -Eq -- "nucleus bootstrap ${_trailer}\$" "$_trace"; then
    assert_pass "$_label"
  else
    assert_fail "$_label" "trace=[$(tr '\n' ' ' <"$_trace")]"
  fi
}

_default_rc=0
stub_forward "$tmp/bin-default" "$tmp/trace-default" --no-apply --no-ai-sync >"$tmp/default.out" 2>&1 || _default_rc=$?
if [ "$_default_rc" -eq 0 ]; then
  assert_pass "bootstrap.sh exits 0 through its uv handover"
else
  assert_fail "bootstrap.sh exits 0 through its uv handover" "rc=$_default_rc: $(tail -c 200 "$tmp/default.out")"
fi
expect_handover "default run hands over without --with-check-deps" "$tmp/trace-default" "--no-apply --no-ai-sync"

_flagged_rc=0
stub_forward "$tmp/bin-flagged" "$tmp/trace-flagged" --no-apply --with-check-deps >"$tmp/flagged.out" 2>&1 || _flagged_rc=$?
if [ "$_flagged_rc" -eq 0 ]; then
  assert_pass "bootstrap.sh exits 0 with --with-check-deps"
else
  assert_fail "bootstrap.sh exits 0 with --with-check-deps" "rc=$_flagged_rc: $(tail -c 200 "$tmp/flagged.out")"
fi
expect_handover "flagged run hands over with --with-check-deps" "$tmp/trace-flagged" "--no-apply --with-check-deps"

finish_tests
