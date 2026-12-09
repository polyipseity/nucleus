#!/usr/bin/env bash
# Bootstrap-versions.env is the exact, bidirectional bootstrap set split into
# two platform families (POSIX, Windows). The four conditions for these
# structural assertions: (1) no behavioural enforcement point exists for
# membership across three installers, (2) matches anchor to section markers,
# key syntax and declared tool lists, (3) every failure names the missing or
# undeclared tool, and (4) no other suite compares env keys with installer
# lists. The flake attrs are derived from the same env file; this suite proves
# neither installer can drift from it.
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
require_command pwsh "bootstrap-deps parity tests require pwsh to check generated PowerShell completions"

ENV_FILE="$REPO_ROOT/scripts/bootstrap-versions.env"
POSIX_INSTALLER="$REPO_ROOT/scripts/bootstrap.sh"
PS_INSTALLER="$REPO_ROOT/scripts/bootstrap.ps1"
FLAKE="$REPO_ROOT/src/flake.nix"
CORE="$REPO_ROOT/src/modules/core.nix"
SPEC="$REPO_ROOT/src/modules/completions/nucleus-cli-spec.json"
CI="$REPO_ROOT/.github/workflows/ci.yml"

MARKER_POSIX_PROVISION='# --- PROVISION: POSIX -----------------------------------------------------'
MARKER_POSIX_CHECK='# --- CHECK-ONLY: POSIX ----------------------------------------------------'
MARKER_WINDOWS_PROVISION='# --- PROVISION: WINDOWS ---------------------------------------------------'
MARKER_WINDOWS_CHECK='# --- CHECK-ONLY: WINDOWS --------------------------------------------------'

POSIX_PROVISION_TOOLS='bun gnupg libnotify packer sops ssh-to-age treefmt uv'
POSIX_CHECK_TOOLS='actionlint check-jsonschema pinact shfmt taplo yamllint yq zizmor'
WINDOWS_PROVISION_TOOLS='bun gnupg packer sops ssh-to-age treefmt uv'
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

# RED fallback: the pre-change flake has literal paths lists, so read those to
# name the tools that are missing from the declared set.
flake_literal_tools() { # <attr> <pkgs prefix>
  awk -v attr="$1" -v prefix="$2" '
    index($0, attr " = pkgs" prefix ".symlinkJoin") { block = 1 }
    block && /paths = \[/ { paths = 1 }
    paths && /\];/ { paths = 0; block = 0 }
    paths && match($0, /pkgs(Mac|Linux)\.[A-Za-z0-9_.-]+/) {
      name = substr($0, RSTART, RLENGTH); sub(/^pkgs(Mac|Linux)\./, "", name); print name
    }
    paths && /mkTreefmtWrapper/ { print "treefmt" }
  ' "$FLAKE" | LC_ALL=C sort -u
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
  for _pair in 'bootstrap-deps:posixProvision:Linux' 'bootstrap-check-deps:posixCheck:Linux'; do
    _attr="${_pair%%:*}" _rest="${_pair#*:}" _pkgs="${_pair##*:}"
    _section="${_rest%%:*}"
    _expected="$(section_keys_to_tools "$([ "$_section" = posixProvision ] && printf '%s\n' "$posix_provision_keys" || printf '%s\n' "$posix_check_keys")")"
    if [ "$_system" = aarch64-darwin ] && [ "$_section" = posixProvision ]; then
      _expected="$(printf '%s\n' "$_expected" | grep -vx 'libnotify' || true)"
    fi
    if _actual="$(nix_tools "$_attr" "$_system")"; then
      compare_tool_sets "$_attr $_system matches env $_section keys" "$_expected" "$_actual"
    else
      assert_fail "nix evaluates $_attr $_system tool list" "$(printf '%s\n' "$_actual" | head -c 200)"
      _actual="$(flake_literal_tools "$_attr" "$_pkgs")"
      compare_tool_sets "$_attr $_system matches env $_section keys" "$_expected" "$_actual"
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

section 3 "PowerShell install routing follows the same sections"

# shellcheck disable=SC2016 # reason: grepping for the literal removed variable name.
if grep -q '\$checkTools' "$PS_INSTALLER"; then
  for _tool in $WINDOWS_CHECK_TOOLS; do
    assert_fail "check tool $_tool is installed from a declared key" "hardcoded \$checkTools block in $PS_INSTALLER bypasses the env file"
  done
else
  assert_pass "bootstrap.ps1 has no hardcoded \$checkTools list"
fi

if grep -Fq -- "$MARKER_WINDOWS_PROVISION" "$PS_INSTALLER" && grep -Fq -- "$MARKER_WINDOWS_CHECK" "$PS_INSTALLER"; then
  assert_pass "bootstrap.ps1 declares provision and check-only install section markers"
  awk -v start="$MARKER_WINDOWS_PROVISION" -v stop="$MARKER_WINDOWS_CHECK" '
    { sub(/\r$/, "") }
    $0 == start { inside = 1; next }
    $0 == stop { inside = 0 }
    inside { print }
  ' "$PS_INSTALLER" >"$tmp/ps-provision.txt"
  awk -v start="$MARKER_WINDOWS_CHECK" '
    { sub(/\r$/, "") }
    $0 == start { inside = 1; next }
    inside && /^# ---/ { inside = 0 }
    inside { print }
  ' "$PS_INSTALLER" >"$tmp/ps-check.txt"
  for _tool in $WINDOWS_PROVISION_TOOLS; do
    if grep -Fiq -- "'$_tool'" "$tmp/ps-provision.txt"; then
      assert_pass "bootstrap.ps1 routes provision tool $_tool unconditionally"
    else
      assert_fail "bootstrap.ps1 routes provision tool $_tool unconditionally" "no '$_tool' case in provision install section"
    fi
  done
  for _tool in $WINDOWS_CHECK_TOOLS; do
    if grep -Fiq -- "'$_tool'" "$tmp/ps-check.txt"; then
      assert_pass "bootstrap.ps1 routes check tool $_tool from the check-only section"
    else
      assert_fail "bootstrap.ps1 routes check tool $_tool from the check-only section" "no '$_tool' case in check-only install section"
    fi
    if grep -Fiq -- "'$_tool'" "$tmp/ps-provision.txt"; then
      assert_fail "check tool $_tool is never installed unconditionally" "found in provision install section"
    else
      assert_pass "check tool $_tool is never installed unconditionally"
    fi
  done
  if grep -Eq 'if \(.*WithCheckDeps' "$tmp/ps-check.txt"; then
    assert_pass "bootstrap.ps1 gates the check-only install section on -WithCheckDeps"
  else
    assert_fail "bootstrap.ps1 gates the check-only install section on -WithCheckDeps" "no flag guard before the check-only install section"
  fi
else
  assert_fail "bootstrap.ps1 declares provision and check-only install section markers" "missing section markers"
fi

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

section 5 "explicit opt-in flag on every surface, default off"

if grep -Fq -- '[--with-check-deps]' "$POSIX_INSTALLER" && grep -Fq -- '--with-check-deps)' "$POSIX_INSTALLER"; then
  assert_pass "bootstrap.sh accepts --with-check-deps"
else
  assert_fail "bootstrap.sh accepts --with-check-deps" "missing from usage or flag parser"
fi
# shellcheck disable=SC2016 # reason: grepping for a literal assignment containing $.
if grep -Fq -- 'with_check_deps="${NUCLEUS_BOOTSTRAP_CHECK_DEPS:-false}"' "$POSIX_INSTALLER"; then
  assert_pass "bootstrap.sh defaults check deps to off"
else
  assert_fail "bootstrap.sh defaults check deps to off" "missing default-off assignment"
fi
# shellcheck disable=SC2016 # reason: grepping for a literal PowerShell switch declaration containing $.
if grep -Fq -- '[switch]$WithCheckDeps' "$PS_INSTALLER" && grep -Fq -- 'NUCLEUS_BOOTSTRAP_CHECK_DEPS' "$PS_INSTALLER"; then
  assert_pass "bootstrap.ps1 accepts -WithCheckDeps with env fallback"
else
  assert_fail "bootstrap.ps1 accepts -WithCheckDeps with env fallback" "missing switch or env fallback"
fi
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
  assert_pass "generated zsh completions match the updated CLI spec"
else
  assert_fail "generated zsh completions match the updated CLI spec" "$(head -c 200 "$tmp/completions.out")"
fi
if NUCLEUS_REPO_ROOT="$REPO_ROOT" pwsh -NoLogo -NoProfile -NonInteractive -File \
  "$REPO_ROOT/src/scripts/completions/gen-completions.ps1" -Check >"$tmp/ps-completions.out" 2>&1; then
  assert_pass "generated PowerShell flag inventory matches the updated CLI spec"
else
  assert_fail "generated PowerShell flag inventory matches the updated CLI spec" "$(head -c 200 "$tmp/ps-completions.out")"
fi

section 6 "dry-run PATH probe: no check-only install without the flag"

stub_bootstrap() { # <with-flag> <fake bin> <trace> <extra check binaries> [omit-notify]
  local _with_flag="$1" _bin="$2" _trace="$3" _extras="$4" _omit_notify="${5:-false}" _tool
  local _base='gpg sops ssh-to-age uv treefmt packer bun'
  if [ "$_omit_notify" != true ]; then
    _base="$_base notify-send"
  fi
  mkdir -p "$_bin"
  for _tool in $_base $_extras; do
    : >"$_bin/$_tool"
    chmod +x "$_bin/$_tool"
  done
  cat >"$_bin/nix" <<'STUB'
#!/usr/bin/env bash
printf '%s\n' "$*" >>"$NUCLEUS_TEST_BOOTSTRAP_TRACE"
exit 0
STUB
  chmod +x "$_bin/nix"
  local _args=(--no-apply --no-ai-sync --force-admin)
  if [ "$_with_flag" = true ]; then
    _args+=(--with-check-deps)
  fi
  env -u NUCLEUS_BOOTSTRAP_CHECK_DEPS \
    HOME="$tmp/empty-home" \
    NUCLEUS_REPO_ROOT="$REPO_ROOT" \
    NUCLEUS_TEST_BOOTSTRAP_TRACE="$_trace" \
    PATH="$_bin:/usr/bin:/bin" \
    bash "$POSIX_INSTALLER" "${_args[@]}"
}

_default_rc=0
stub_bootstrap false "$tmp/bin-default" "$tmp/trace-default" '' >"$tmp/default.out" 2>&1 || _default_rc=$?
if [ "$_default_rc" -eq 0 ]; then
  assert_pass "bootstrap.sh dry-run succeeds without --with-check-deps"
else
  assert_fail "bootstrap.sh dry-run succeeds without --with-check-deps" "rc=$_default_rc: $(tail -c 200 "$tmp/default.out")"
fi
if grep -Fq -- "profile add $REPO_ROOT/src#bootstrap-deps" "$tmp/trace-default" && ! grep -Fq -- 'bootstrap-check-deps' "$tmp/trace-default"; then
  assert_pass "default dry-run installs provision deps only"
else
  assert_fail "default dry-run installs provision deps only" "$(cat "$tmp/trace-default")"
fi

_flagged_rc=0
stub_bootstrap true "$tmp/bin-flagged" "$tmp/trace-flagged" 'actionlint pinact shfmt taplo yq zizmor yamllint check-jsonschema' >"$tmp/flagged.out" 2>&1 || _flagged_rc=$?
if [ "$_flagged_rc" -eq 0 ]; then
  assert_pass "bootstrap.sh dry-run succeeds with --with-check-deps"
else
  assert_fail "bootstrap.sh dry-run succeeds with --with-check-deps" "rc=$_flagged_rc: $(tail -c 200 "$tmp/flagged.out")"
fi
if grep -Fq -- "profile add $REPO_ROOT/src#bootstrap-check-deps" "$tmp/trace-flagged"; then
  assert_pass "flagged dry-run installs bootstrap-check-deps"
else
  assert_fail "flagged dry-run installs bootstrap-check-deps" "$(cat "$tmp/trace-flagged")"
fi

_missing_rc=0
stub_bootstrap true "$tmp/bin-missing" "$tmp/trace-missing" '' >"$tmp/missing.out" 2>&1 || _missing_rc=$?
if [ "$_missing_rc" -ne 0 ] && grep -Eq 'actionlint|pinact|check-jsonschema' "$tmp/missing.out"; then
  assert_pass "verify_bootstrap_deps fails loudly when flagged check binaries are absent"
else
  assert_fail "verify_bootstrap_deps fails loudly when flagged check binaries are absent" "rc=$_missing_rc: $(tail -c 200 "$tmp/missing.out")"
fi

_scope_rc=0
stub_bootstrap false "$tmp/bin-scope" "$tmp/trace-scope" '' true >"$tmp/scope.out" 2>&1 || _scope_rc=$?
if [ "$(uname -s)" = Darwin ]; then
  if [ "$_scope_rc" -eq 0 ]; then
    assert_pass "macOS dry-run skips the Linux-scoped notify-send check"
  else
    assert_fail "macOS dry-run skips the Linux-scoped notify-send check" "rc=$_scope_rc: $(tail -c 200 "$tmp/scope.out")"
  fi
else
  if [ "$_scope_rc" -ne 0 ] && grep -q 'notify-send' "$tmp/scope.out"; then
    assert_pass "Linux dry-run requires the Linux-scoped notify-send binary"
  else
    assert_fail "Linux dry-run requires the Linux-scoped notify-send binary" "rc=$_scope_rc: $(tail -c 200 "$tmp/scope.out")"
  fi
fi

finish_tests
