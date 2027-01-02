# tests/src/nucleus_packages/nixpkgs-overrides-tests.nix: local litellm recipe, the override
# mechanism's documentation, and the Darwin strip fix it must preserve.
#
# Verifies:
#   - the recipe pins 1.109.0 with fixed source and cargo vendor hashes, and
#     keeps its patch and maturin fix in place (hashes are not recomputed here)
#   - the overlay entry calls the local recipe and carries all three markers
#   - both override docs cover any package, both entry shapes, the markers,
#     the removal rule, and the never-delete invariant
#   - the litellm overlay keeps the Darwin stripExclude fix scoped to Darwin
#   - both OpenCode Go deployments use the first-class provider without api_base,
#     carry the static session-id fallback, and match the Windows uv pin
#   - the recorded pinned nixpkgs sccache version matches the pinned nixpkgs package
#
# Run with:
#   NIX_PATH="nixpkgs=/nix/store/pnb7zm1bb7a7i5005i7h5r1gh45p554i-source" \
#     nix-instantiate --eval --strict tests/src/nucleus_packages/nixpkgs-overrides-tests.nix

let
  inherit (import ../../lib.nix) assert';
  lib = import <nixpkgs/lib>;

  repoRoot = ../../..;
  readRepo = path: builtins.readFile (repoRoot + "/${path}");
  hasRepoPath = path: builtins.pathExists (repoRoot + "/${path}");

  overrides = readRepo "src/nucleus_packages/nixpkgs-overrides.nix";
  pkgsLinux = import <nixpkgs> { system = "x86_64-linux"; };
  sccacheRecord = lib.findFirst (line: lib.hasPrefix "# sccache: pinned nixpkgs version " line) null (
    lib.splitString "\n" overrides
  );
  sccacheRecorded =
    if sccacheRecord == null then
      null
    else
      lib.removePrefix "# sccache: pinned nixpkgs version " sccacheRecord;
  sccacheRecordedText = if sccacheRecorded == null then "<missing>" else sccacheRecorded;
  recipe = readRepo "src/nucleus_packages/litellm-1.109.nix";
  config = readRepo "src/nucleus_ai/configs/litellm/config.yml";
  lockfile = builtins.fromJSON (readRepo "src/lockfiles/lockfile.json");
  windowsUvSetup = readRepo "src/nucleus_windows/setup_uv.py";
  instruction = readRepo ".agents/instructions/nixpkgs-overrides.instructions.md";
  reference = readRepo ".agents/skills/nucleus-platform/references/nixpkgs-overrides.md";

  litellmEntry = lib.substring 0 2200 (
    lib.last (lib.splitString "# TEMPORARY: litellm 1.109" overrides)
  );
  markerCount = marker: builtins.length (lib.splitString marker overrides) - 1;
  commentCount = marker: builtins.length (lib.splitString marker config) - 1;

  docsCoverMechanism =
    text:
    lib.hasInfix "nixpkgsNext.legacyPackages" text
    && lib.hasInfix "prev.callPackage" text
    && lib.hasInfix "# TEMPORARY:" text
    && lib.hasInfix "# REMOVE WHEN:" text
    && lib.hasInfix "# WHY:" text
    && lib.hasInfix "Never delete" text;

  tests = [
    (assert' (lib.hasInfix "version = \"1.109.0\";" recipe) "local litellm recipe must build 1.109.0")
    (assert' (lib.hasInfix "tag = \"v\${finalAttrs.version}\";" recipe) "recipe must keep tag interpolation")
    (assert' (lib.hasInfix "sha256-3po3iTOyfsVazsETy6DM5J028Eai1BGk6wuPUzgtP10=" recipe) "recipe must carry the computed source hash")
    (assert' (lib.hasInfix "sha256-PhndTjoAiErqUhcEFiCTYfdA9s1agX9geRC7jGleQkU=" recipe) "recipe must carry the computed cargo vendor hash")
    (assert' (!lib.hasInfix "hash = \"\";" recipe) "recipe must not keep an empty hash")
    (assert' (hasRepoPath "src/nucleus_packages/model-cost-map-retry-wait-for-import.patch") "patch must sit beside the recipe")
    (assert' (lib.hasInfix "./model-cost-map-retry-wait-for-import.patch" recipe) "recipe must reference its local patch")
    (assert' (lib.hasInfix "maturin>=1.0,<2.0" recipe) "recipe must keep the maturin relaxation")
    (assert' (
      lib.hasInfix "aws-lc" recipe && lib.hasInfix "oniguruma" recipe
    ) "recipe must keep its native build inputs")
    (assert' (lib.hasInfix "nextPkgs.python3Packages.callPackage ./litellm-1.109.nix { };" overrides) "overlay must call the local recipe in the Python scope")
    (assert' (lib.hasInfix "# REMOVE WHEN:" litellmEntry) "litellm entry needs a removal condition")
    (assert' (lib.hasInfix "# WHY a local recipe" litellmEntry) "litellm entry needs its source rationale")
    (assert' (
      markerCount "# TEMPORARY:" >= 3 && markerCount "# REMOVE WHEN:" >= 3 && markerCount "# WHY" >= 3
    ) "every override entry needs all three markers")
    (assert' (docsCoverMechanism instruction) "instruction must cover any package, both shapes, markers, and removal")
    (assert' (docsCoverMechanism reference) "reference must cover any package, both shapes, markers, and removal")
    (assert' (lib.hasInfix "prev.lib.optionalAttrs prev.stdenv.hostPlatform.isDarwin" litellmEntry) "Darwin strip fix must stay scoped to Darwin")
    (assert' (lib.hasInfix "toPythonApplication" litellmEntry) "overlay must expose litellm as a Python application")
    (assert' (
      lib.hasInfix "optional-dependencies.proxy" litellmEntry
      && lib.hasInfix "optional-dependencies.extra_proxy" litellmEntry
      && lib.hasInfix "optional-dependencies.proxy-runtime" litellmEntry
    ) "overlay must merge litellm proxy extras into dependencies")
    (assert' (
      lib.hasInfix "stripExclude" litellmEntry
      && lib.hasInfix "\"*.ico\"" litellmEntry
      && lib.hasInfix "\"*.cur\"" litellmEntry
    ) "Darwin strip fix must keep both strip exclusions")
    (assert' (lib.hasInfix "model: opencode_go/deepseek-v4.1-flash" config) "flash deployment must use opencode_go")
    (assert' (lib.hasInfix "model: opencode_go/iceman-contributor-free" config) "free deployment must use opencode_go")
    (assert' (
      !lib.hasInfix "api_base: https://opencode.ai/zen/go/v1" config
    ) "opencode_go deployments must not set api_base")
    (assert' (
      commentCount "api_key: os.environ/KEY_AI_OPENCODE_GO" == 2
    ) "both opencode deployments must keep their key")
    (assert' (
      commentCount "OpenCode Go wants a stable per-conversation session id." == 1
    ) "session-id rationale must appear once")
    (assert' (
      commentCount "x-opencode-session" == 0
    ) "opencode_go deployments must not declare a literal session header")
    (assert' (sccacheRecorded != null)
      "nixpkgs-overrides.nix must record the pinned nixpkgs sccache version as '# sccache: pinned nixpkgs version <version>'"
    )
    (assert' (pkgsLinux.sccache.version == sccacheRecorded)
      "recorded sccache version ${sccacheRecordedText} differs from pinned nixpkgs sccache ${pkgsLinux.sccache.version}"
    )
    (assert' (
      lockfile.uv.litellm == "1.109.0"
      && lib.hasInfix "opencode_go/deepseek-v4.1-flash" config
      && lib.hasInfix "opencode_go/iceman-contributor-free" config
      && lib.hasInfix "_LOCKFILE = Path(\"src\") / \"lockfiles\" / \"lockfile.json\"" windowsUvSetup
      && lib.hasInfix "_LOCKFILE_KEY = \"uv\"" windowsUvSetup
    ) "Windows uv litellm pin must serve the shared config's opencode_go providers")
  ];
in
{
  inherit tests;
  success = builtins.all (test: test == null) tests;
  message = "litellm 1.109 override, sccache version record, docs, Darwin fix, and provider config";
}
