# src/modules/qmd.nix - pinned GGUF weights for the qmd semantic index.
#
# The qmd package is declared in the host package registries. This module owns
# the three GGUF files that qmd otherwise downloads on first use. The lockfile
# is the single pin authority, and pkgs.fetchurl verifies each SRI hash before
# any activation step runs.
#
# WHY a copy rather than a store symlink: a symlink under the home directory is
# not a GC root, so collection can leave qmd pointing at a dead store path.
{
  config,
  lib,
  pkgs,
  ...
}:
let
  inherit (lib) mkIf mkEnableOption;

  cfg = config.programs.qmd;

  activationBundle = pkgs.callPackage ./lib/script-tree.nix { };

  nucleusUserRoot =
    if pkgs.stdenv.hostPlatform.isDarwin then
      "${config.home.homeDirectory}/Library/Application Support/nucleus"
    else
      "${config.home.homeDirectory}/.local/share/nucleus";

  lockfile = builtins.fromJSON (builtins.readFile ../lockfiles/lockfile.json);

  models = lib.mapAttrsToList (file: pin: {
    inherit file;
    source =
      (pkgs.fetchurl {
        inherit (pin) url hash;
        name = file;
      }).outPath;
  }) (lockfile.qmd or { });
in
{
  options.programs.qmd.provisionModels =
    mkEnableOption "deployment of the pinned qmd GGUF models"
    // {
      default = true;
    };

  config = mkIf cfg.provisionModels {
    home.activation.fetchQmdModels = lib.hm.dag.entryAfter [ "writeBoundary" ] ''
      # QMD_CONFIG_DIR and INDEX_PATH point here; the pinned index is durable
      # state, not a cache, so both parents must exist before the first run.
      "${pkgs.coreutils}/bin/mkdir" -p \
        "${nucleusUserRoot}/config/qmd" \
        "${nucleusUserRoot}/state/qmd"
      "${activationBundle}/src/scripts/agents/provision-qmd-models.sh" \
        "${nucleusUserRoot}/models/qmd" \
        "${pkgs.coreutils}/bin/sha256sum" \
        "${pkgs.jq}/bin/jq" \
        '${builtins.toJSON models}'
    '';
  };
}
