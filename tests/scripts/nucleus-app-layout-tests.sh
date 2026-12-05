#!/usr/bin/env bash
# Layout tests: every writeNucleusShellApplication call site produces one
# identical $out layout; $out/scripts and $out/src are symlinks to the
# shared bundles, and the entry script is reachable at $out/<scriptName>.sh.
# This guards the uniform-layout refactor: no per-call-site divergence, no
# repo-root detection, no bundleDefault toggle.
#
# Also guards the script tree's input set: it must depend on the script
# directories only, never on the whole src/ tree (which would re-key the
# shared tree, and every app built from it, on any edit under src/).
#
# Representative packages:
#   - nucleus-logs          (scripts/-prefixed entry: scripts/logs)
#   - nucleus-apply         (ported Python command: text= wrapper)
#   - nucleus-bootstrap     (ported Python command: text= wrapper)
#   - nucleus-check         (pwsh subcommand: text= wrapper, no scriptName)
#   - nucleus-gc            (ported Python command: text= wrapper)
#   - nucleus-utils         (ported Python command: text= wrapper, no scriptName)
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
# Non-text packages: entry script reachable at $out/<scriptName>.sh.
declare -A ENTRY_SCRIPT=(
  ["nucleus-ai"]=scripts/ai.sh
  ["nucleus-config"]=scripts/config.sh
  ["nucleus-logs"]=scripts/logs.sh
  ["nucleus-svc"]=scripts/svc.sh
  ["nucleus-update"]=scripts/update.sh
  ["nucleus-vm"]=scripts/vm.sh
  ["nucleus-cloud"]=scripts/cloud.sh
)
# Text-mode packages: script is inlined into $out/bin/nucleus-<name> (no
# $out/<scriptName>.sh). The uniform $out/scripts + $out/src still apply.
declare -A TEXT_PKG=(
  ["nucleus-apply"]=1
  ["nucleus-bootstrap"]=1
  ["nucleus-check"]=1
  ["nucleus-gc"]=1
  ["nucleus-test"]=1
  ["nucleus-utils"]=1
)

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
  local out
  out=$(pkg_path "$pkg") || return 1
  local entry="${ENTRY_SCRIPT[$pkg]:-}"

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

  # Entry script reachable at $out/<scriptName>.sh (non-text packages).
  if [ -n "${TEXT_PKG[$pkg]:-}" ]; then
    if [ -f "$out/bin/$pkg" ]; then
      assert_pass "$pkg: text-mode entry at \$out/bin/$pkg"
    else
      assert_fail "$pkg: text-mode entry at \$out/bin/$pkg" "missing"
      return
    fi
  elif [ -n "${entry:-}" ] && [ -f "$out/$entry" ]; then
    assert_pass "$pkg: entry script at \$out/$entry"
  else
    assert_fail "$pkg: entry script at \$out/$entry" "missing"
    return
  fi

  # Host-script regression: scripts/lib/lib must resolve from $out/src/scripts
  # (the shared script-tree), so SCRIPT_DIR/../src/scripts/lib/lib.sh works.
  if [ -e "$out/src/scripts/lib/lib.sh" ]; then
    assert_pass "$pkg: \$out/src/scripts/lib/lib.sh present"
  else
    assert_fail "$pkg: \$out/src/scripts/lib/lib.sh present" "missing"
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
  local host extra
  for host in MacBook NixOS; do
    if [ -d "$tree/hosts/$host/scripts" ]; then
      assert_pass "script tree bundles src/hosts/$host/scripts"
    else
      assert_fail "script tree bundles src/hosts/$host/scripts" "missing"
    fi
  done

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

  script="$out/scripts/update.sh"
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
