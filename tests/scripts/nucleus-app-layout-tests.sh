#!/usr/bin/env bash
# Layout tests: one built app proves the shared $out layout, and the derivation
# graph pins every registered command to that builder and to its own Python
# package.
#
# WHY one build: writeNucleusShellApplication is the only builder that produces
# a nucleus executable and mkNucleusApps is the only registration, so the
# $out/bin entry, the $out/src symlink and the bundled tree are the builder's
# shape rather than an app's. Section 4 reads, per app, the same derivations a
# build would consume. A second builder, or a wrapper body that branches on a
# per-app argument, is what would make one sample insufficient. Building every
# command instead asked the store for each app's runtimeInputs closure
# (powershell, bun, camilladsp, litellm, rclone, android-tools, ...) to check
# four paths per app, and on a cold store that is what pushed this suite past
# its deadline.
#
# The one build is nucleus-gc: sections 2 and 3 already inspect its tree, and
# its runtimeInputs exercise the PATH branch of the wrapper.
#
# Section 2 guards the script tree's input set: it must depend on the script
# directories and the named Python packages only, never on the whole src/ tree
# (which would re-key the shared tree, and every app built from it, on any edit
# under src/).
#
# Section 3 guards bundled bash-shebang pinning.
#
# Section 4 guards the registration: every nucleus-* package the flake exports
# is a `<name>-nucleus-app` derivation with one nucleus-script-tree input, and
# that tree carries src/nucleus and src/nucleus_<name>.
#
# Dependencies: nix (with flakes enabled), jq.

set -euo pipefail

SCRIPT_DIR="$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)"
REPO_ROOT="$(CDPATH='' cd -- "$SCRIPT_DIR/../.." && pwd -P)"
# shellcheck source=./test-lib.sh
. "$SCRIPT_DIR/test-lib.sh"

cd "$REPO_ROOT"

# The only app this suite builds, for the reasons in the header.
SAMPLE_PACKAGE=nucleus-gc

echo "Building $SAMPLE_PACKAGE..."
SAMPLE_JSON=$(nix build --no-link --json "./src#$SAMPLE_PACKAGE")
SAMPLE_OUT=$(printf '%s' "$SAMPLE_JSON" | jq -r '.[0].outputs.out')
SAMPLE_DRV=$(printf '%s' "$SAMPLE_JSON" | jq -r '.[0].drvPath')
echo "Build complete."

test_layout() {
  local pkg="$1"
  local out module
  out="$SAMPLE_OUT"

  # $out/src must exist and be a symlink.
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

  # Host-script regression: the shared tree must resolve from
  # $out/src/scripts, so SCRIPT_DIR/../lib/bash-guard.sh works in a bundled script.
  if [ -e "$out/src/scripts/lib/bash-guard.sh" ]; then
    assert_pass "$pkg: \$out/src/scripts/lib/bash-guard.sh present"
  else
    assert_fail "$pkg: \$out/src/scripts/lib/bash-guard.sh present" "missing"
  fi
}

section 1 "Uniform writeNucleusShellApplication \$out layout ($SAMPLE_PACKAGE)"
test_layout "$SAMPLE_PACKAGE"

section 2 "Script tree input set"

test_script_tree_inputs() {
  local tree tree_drv refs
  # $out/src is a symlink to <nucleus-script-tree>/src, and the derivation's
  # references expose that tree's inputs. The drv path comes from the build
  # JSON rather than `nix-store --deriver` because a substituted output can be
  # registered as the literal `unknown-deriver`, which would die under set -e
  # and skip the tally instead of reporting a named failure.
  tree="$(readlink -f "$SAMPLE_OUT/src")"
  tree_drv="$SAMPLE_DRV"
  if ! refs="$(nix-store -q --references "$tree_drv")"; then
    assert_fail "script tree derivation references are readable" "nix-store -q --references $tree_drv failed"
    return
  fi

  if printf '%s\n' "$refs" | grep -qE '/[0-9a-z]{32}-src$'; then
    assert_fail "script tree has no whole-src/ input" "$(printf '%s\n' "$refs" | grep -E '/[0-9a-z]{32}-src$')"
  else
    assert_pass "script tree has no whole-src/ input"
  fi

  # Host script trees and the platform modules are compiled from the live
  # checkout by the module that needs them, so the shared tree carries neither.
  local bundled=""
  for extra in hosts modules platforms nucleus_apply nucleus_bootstrap nucleus_utils; do
    if [ -e "$tree/$extra" ]; then
      bundled="$bundled src/$extra"
    fi
  done
  if [ -n "$bundled" ]; then
    assert_fail "script tree bundles scripts/ and the named packages only" "present:$bundled"
  else
    assert_pass "script tree bundles scripts/ and the named packages only"
  fi

  # The tree names its Python packages one by one, so they must reach it.
  local extra
  for extra in nucleus nucleus_gc; do
    if [ -e "$tree/$extra" ]; then
      assert_pass "$SAMPLE_PACKAGE tree carries src/$extra"
    else
      assert_fail "$SAMPLE_PACKAGE tree carries src/$extra" "missing"
    fi
  done
}

test_script_tree_inputs

section 3 "Bundled bash shebang pinning ($SAMPLE_PACKAGE)"
test_bundled_bash_shebang_pinning() {
  local pkg out script first
  pkg="$SAMPLE_PACKAGE"
  out="$SAMPLE_OUT"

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
  done < <(find -L "$out/src" -type f -name '*.sh' -print0)

  if [ "$bad_env" -eq 0 ]; then
    assert_pass "no bundled *.sh starts with #!/usr/bin/env bash"
  else
    assert_fail "no bundled *.sh starts with #!/usr/bin/env bash" "found at least one"
  fi

  # Named sample: the one tracked script that still carries the env shebang.
  script="$out/src/scripts/tests/test-lib.sh"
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

section 4 "Every registered command comes from the one app builder"

test_registered_apps() {
  local system apps_json name drv short module expected drv_name tree refs
  local checked=0

  # WHY --impure: the flake's packages output is keyed by system, and a pure
  # flake evaluation has no builtins.currentSystem to pick the running one.
  if ! system=$(nix eval --raw --impure --expr builtins.currentSystem); then
    assert_fail "the running Nix system is readable" "nix eval builtins.currentSystem failed"
    return
  fi

  # WHY the name filter: nucleus-apps is the generated command manifest
  # (writeText), not a command, so it has no app derivation. Every other
  # nucleus-* attribute is a mkNucleusApps entry.
  # WHY SC2016: the single-quoted text is Nix, not shell; its `${name}` is
  # attribute access, and expanding it here would hand nix a literal path.
  # shellcheck disable=SC2016  # check-suppress:suppression_doc: the quoted text is Nix, so its ${name} must not expand.
  if ! apps_json=$(nix eval --json "./src#packages.$system" --apply '
    ps: builtins.mapAttrs (name: pkg: pkg.drvPath) (builtins.listToAttrs (map
      (name: { inherit name; value = ps.${name}; })
      (builtins.filter
        (name: name != "nucleus-apps" && builtins.match "nucleus-[a-z]+(-[a-z]+)*" name != null)
        (builtins.attrNames ps))))
  '); then
    assert_fail "flake package derivations are readable" "nix eval ./src#packages.$system failed"
    return
  fi

  while IFS=$'\t' read -r name drv; do
    short="${name#nucleus-}"
    module="nucleus_${short//-/_}"
    expected="$short-nucleus-app"
    drv_name="$(basename "$drv")"
    drv_name="${drv_name#*-}"
    drv_name="${drv_name%.drv}"
    checked=$((checked + 1))

    # The builder names its derivation from the same argument it inlines into
    # $out/bin/nucleus-<name>, so this pins both the entry command and the
    # builder; a hand-written app derivation does not match.
    if [ "$drv_name" = "$expected" ]; then
      assert_pass "$name: built by writeNucleusShellApplication"
    else
      assert_fail "$name: built by writeNucleusShellApplication" "derivation is $drv_name, not $expected"
    fi

    # One app links one shared tree; a missing or duplicated input means the
    # app does not resolve $out/src the way the wrapper expects.
    tree="$(nix-store -q --references "$drv" | grep -E 'nucleus-script-tree\.drv$' || true)"
    if [ -n "$tree" ] && [ "$(printf '%s\n' "$tree" | wc -l)" -eq 1 ]; then
      assert_pass "$name: links one shared script tree"
    else
      assert_fail "$name: links one shared script tree" "found: ${tree:-none}"
      continue
    fi

    if ! refs="$(nix-store -q --references "$tree")"; then
      assert_fail "$name: tree references are readable" "nix-store -q --references $tree failed"
      continue
    fi

    # The wrapper imports both, so both have to be inputs of the tree; the
    # tree derivation copies exactly the names it is given and nothing else.
    local missing=""
    local extra
    for extra in nucleus "$module"; do
      printf '%s\n' "$refs" | grep -qE "/[0-9a-z]{32}-${extra}$" || missing="$missing src/$extra"
    done
    if [ -n "$missing" ]; then
      assert_fail "$name: tree carries src/nucleus and src/$module" "missing:$missing"
    else
      assert_pass "$name: tree carries src/nucleus and src/$module"
    fi
  done < <(printf '%s' "$apps_json" | jq -r 'to_entries[] | [.key, .value] | @tsv')

  # A filter that stopped matching would leave the loop with nothing to assert,
  # and the tally would still pass.
  if [ "$checked" -eq 0 ]; then
    assert_fail "registered apps were read from the flake" "no nucleus-* package matched"
  fi
  if ! printf '%s' "$apps_json" | jq -e 'has("nucleus-gc") and has("nucleus-utils")' >/dev/null; then
    assert_fail "the sample and the utility app are registered" "nucleus-gc or nucleus-utils missing from the flake"
  fi
}

test_registered_apps

# --- Summary -----------------------------------------------------------------
finish_tests
