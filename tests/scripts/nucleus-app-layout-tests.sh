#!/usr/bin/env bash
# Layout tests: every writeNucleusShellApplication call site produces one
# identical $out layout; $out/scripts and $out/src are symlinks to the
# shared bundles, and every command runs from $out/bin/nucleus-<name> with its
# Python module importable from $out/src.
# This guards the uniform-layout refactor: no per-call-site divergence, no
# repo-root detection, no bundleDefault toggle.
#
# Also guards the script tree's input set: it must depend on the script
# directories only, never on the whole src/ tree (which would re-key the
# shared tree, and every app built from it, on any edit under src/).
#
# Representative packages:
#   - nucleus-cloud         (ported Python command: text= wrapper)
#   - nucleus-apply         (ported Python command: text= wrapper)
#   - nucleus-bootstrap     (ported Python command: text= wrapper)
#   - nucleus-check         (pwsh subcommand: text= wrapper, no scriptName)
#   - nucleus-gc            (ported Python command: text= wrapper)
#   - nucleus-svc           (ported Python command: text= wrapper)
#   - nucleus-utils         (ported Python command: text= wrapper, no scriptName)
#   - nucleus-vm            (ported Python command: text= wrapper)
#
# Dependencies: nix (with flakes enabled), jq.

set -euo pipefail

SCRIPT_DIR="$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)"
REPO_ROOT="$(CDPATH='' cd -- "$SCRIPT_DIR/../.." && pwd -P)"
# shellcheck source=./test-lib.sh
. "$SCRIPT_DIR/test-lib.sh"

cd "$REPO_ROOT"

# Packages under test, with their expected entry script path under $out.
declare -a LAYOUT_PACKAGES=(
  nucleus-apply
  nucleus-ai
  nucleus-bootstrap
  nucleus-check
  nucleus-config
  nucleus-utils
  nucleus-gc
  nucleus-logs
  nucleus-svc
  nucleus-test
  nucleus-update
  nucleus-vm
  nucleus-cloud
)
# Ported Python packages ship a text-mode wrapper: the command is inlined into
# $out/bin/nucleus-<name>, and its package lives in the bundle's src/ tree. The
# uniform $out/scripts + $out/src layout still applies to every one of them.

echo "Building ${#LAYOUT_PACKAGES[@]} nucleus packages..."

BUILD_JSON=$(nix build --no-link --json \
  "${LAYOUT_PACKAGES[@]/#/./src#}")
echo "Build complete."

declare -a PKG_PATHS
declare -a PKG_DRVS
while IFS=$'\t' read -r _idx _path _drv; do
  PKG_PATHS[_idx]="$_path"
  PKG_DRVS[_idx]="$_drv"
done < <(echo "$BUILD_JSON" | jq -r 'to_entries | .[] | [.key, .value.outputs.out, .value.drvPath] | @tsv')

# Resolve a package's index, output path, or drv path from its name. One loop,
# two fields: the caller keeps its own error handling.
pkg_field() {
  local pkg="$1"
  local field="$2"
  local i
  for i in "${!LAYOUT_PACKAGES[@]}"; do
    if [ "${LAYOUT_PACKAGES[$i]}" = "$pkg" ]; then
      case "$field" in
      out) printf '%s' "${PKG_PATHS[$i]}" ;;
      drv) printf '%s' "${PKG_DRVS[$i]}" ;;
      esac
      return 0
    fi
  done
  echo "error: unknown package $pkg" >&2
  return 1
}

pkg_path() {
  pkg_field "$1" out
}

pkg_drv() {
  pkg_field "$1" drv
}

test_layout() {
  local pkg="$1"
  local out module
  out=$(pkg_path "$pkg") || return 1

  # $out/scripts and $out/src must both exist and be symlinks.
  if [ -L "$out/scripts" ] && [ -e "$out/scripts" ]; then
    assert_pass "$pkg: \$out/scripts is a symlink"
  else
    assert_fail "$pkg: \$out/scripts is a symlink" "missing or not a symlink"
    return
  fi

  if [ -L "$out/src" ] && [ -e "$out/src" ]; then
    assert_pass "$pkg: \$out/src is a symlink"
  else
    assert_fail "$pkg: \$out/src is a symlink" "missing or not a symlink"
    return
  fi

  # Every registered app runs its Python command from $out/bin.
  if [ -f "$out/bin/$pkg" ]; then
    assert_pass "$pkg: entry command at \$out/bin/$pkg"
  else
    assert_fail "$pkg: entry command at \$out/bin/$pkg" "missing"
    return
  fi

  # The wrapper imports this package from $out/src, so the bundled tree has to
  # carry it. Deriving the name keeps a new app from passing on a stale path.
  module="nucleus_${pkg#nucleus-}"
  module="${module//-/_}"
  if [ -f "$out/src/$module/__init__.py" ]; then
    assert_pass "$pkg: \$out/src/$module is importable"
  else
    assert_fail "$pkg: \$out/src/$module is importable" "missing"
  fi

  # Host-script regression: the shared script-tree must resolve from
  # $out/src/scripts, so SCRIPT_DIR/../lib/bash-guard.sh works in a bundled script.
  if [ -e "$out/src/scripts/lib/bash-guard.sh" ]; then
    assert_pass "$pkg: \$out/src/scripts/lib/bash-guard.sh present"
  else
    assert_fail "$pkg: \$out/src/scripts/lib/bash-guard.sh present" "missing"
  fi
}

section 1 "Uniform writeNucleusShellApplication \$out layout"
for pkg in "${LAYOUT_PACKAGES[@]}"; do
  test_layout "$pkg"
done

section 2 "Script tree input set"

test_script_tree_inputs() {
  local app_out tree tree_drv refs
  app_out=$(pkg_path nucleus-gc) || return 1
  # $out/src is a symlink to <nucleus-script-tree>/src, and the derivation's
  # references expose that tree's inputs. The drv path comes from the build
  # JSON rather than `nix-store --deriver` because a substituted output can be
  # registered as the literal `unknown-deriver`, which would die under set -e
  # and skip the tally instead of reporting a named failure.
  tree="$(readlink -f "$app_out/src")"
  tree_drv=$(pkg_drv nucleus-gc) || return 1
  if ! refs="$(nix-store -q --references "$tree_drv")"; then
    assert_fail "script tree derivation references are readable" "nix-store -q --references $tree_drv failed"
    return
  fi

  if printf '%s\n' "$refs" | grep -qE '/[0-9a-z]{32}-src$'; then
    assert_fail "script tree has no whole-src/ input" "$(printf '%s\n' "$refs" | grep -E '/[0-9a-z]{32}-src$')"
  else
    assert_pass "script tree has no whole-src/ input"
  fi

  # Host script trees are still bundled, and nothing outside the script trees
  # is, apart from the Python packages one app asks for by name.
  local host host_dir host_scripts_checked=0
  for host_dir in "$REPO_ROOT"/src/hosts/*/; do
    host="$(basename "$host_dir")"
    [ -d "$host_dir/scripts" ] || continue
    host_scripts_checked=1
    if [ -d "$tree/hosts/$host/scripts" ]; then
      assert_pass "script tree bundles src/hosts/$host/scripts"
    else
      assert_fail "script tree bundles src/hosts/$host/scripts" "missing"
    fi
  done
  if [ "$host_scripts_checked" -eq 0 ]; then
    assert_fail "script tree bundles every host scripts directory" "no src/hosts/*/scripts found"
  fi

  local bundled=""
  for extra in modules nucleus_apply nucleus_bootstrap nucleus_utils; do
    if [ -e "$tree/$extra" ]; then
      bundled="$bundled src/$extra"
    fi
  done
  if [ -n "$bundled" ]; then
    assert_fail "script tree does not bundle non-script src/ trees" "present:$bundled"
  else
    assert_pass "script tree does not bundle non-script src/ trees"
  fi

  # nucleus-gc names its own Python packages, so they must reach its tree and
  # nothing beyond them.
  local extra
  for extra in nucleus nucleus_gc; do
    if [ -e "$tree/$extra" ]; then
      assert_pass "nucleus-gc tree carries src/$extra"
    else
      assert_fail "nucleus-gc tree carries src/$extra" "missing"
    fi
  done

  # The Python packages are scoped to the app whose wrapper imports them, so
  # that scoping must still reach nucleus-utils' own $out/src.
  local utils_tree
  utils_tree="$(readlink -f "$(pkg_path nucleus-utils)/src")"
  for extra in nucleus nucleus_utils; do
    if [ -e "$utils_tree/$extra" ]; then
      assert_pass "nucleus-utils tree carries src/$extra"
    else
      assert_fail "nucleus-utils tree carries src/$extra" "missing"
    fi
  done
}

test_script_tree_inputs

section 3 "Bundled bash shebang pinning (nucleus-gc)"
test_bundled_bash_shebang_pinning() {
  local pkg out script first
  pkg=nucleus-gc
  out=$(pkg_path "$pkg") || return 1

  # No bundled *.sh may keep the unpinned env shebang. Executable bash scripts
  # that used #!/usr/bin/env bash are rewritten to the store bash by the bundle
  # derivation; sourced lib .sh files are left untouched when they have no
  # shebang.
  local bad_env=0
  local shfile
  while IFS= read -r -d '' shfile; do
    first=$(sed -n '1p' "$shfile")
    if [ "$first" = '#!/usr/bin/env bash' ]; then
      bad_env=1
      echo "still env-bash: $shfile" >&2
    fi
  done < <(find -L "$out/scripts" "$out/src" -type f -name '*.sh' -print0 2>/dev/null)

  if [ "$bad_env" -eq 0 ]; then
    assert_pass "no bundled *.sh starts with #!/usr/bin/env bash"
  else
    assert_fail "no bundled *.sh starts with #!/usr/bin/env bash" "found at least one"
  fi

  # Named samples from each bundle (executable entry scripts).
  script="$out/src/scripts/services/log-dirs-init.sh"
  if [ -f "$script" ]; then
    first=$(sed -n '1p' "$script")
    case "$first" in
    '#!'"/nix/store/"*"-bash-"*"/bin/bash")
      assert_pass "sample $script uses store bash"
      ;;
    *)
      assert_fail "sample $script uses store bash" "got: $first"
      ;;
    esac
  else
    assert_fail "sample $script uses store bash" "missing"
  fi

  script="$out/scripts/apply.sh"
  if [ -f "$script" ]; then
    first=$(sed -n '1p' "$script")
    case "$first" in
    '#!'"/nix/store/"*"-bash-"*"/bin/bash")
      assert_pass "sample $script uses store bash"
      ;;
    *)
      assert_fail "sample $script uses store bash" "got: $first"
      ;;
    esac
  else
    assert_fail "sample $script uses store bash" "missing"
  fi
}

test_bundled_bash_shebang_pinning

# --- Summary -----------------------------------------------------------------
finish_tests
