# Declarative ~/.cursor directory layout: bridge to ~/.agents/ for shared
# agent assets and per-entry symlinks into src/users/<user>/cursor/ for
# Cursor-native JSON and hook scripts.
{
  config,
  lib,
  nucleusApps,
  pkgs,
  repoRoot,
  managedUsername ? null,
  username ? null,
  ...
}:
let
  effectiveUsername =
    if managedUsername != null then
      managedUsername
    else if username != null then
      username
    else
      config.home.username;

  activationBundle = pkgs.callPackage ./lib/script-tree.nix { };
in
{
  home.activation = {
    # -------------------------------------------------------------------------
    # symlinkCursorConfig
    # Verify ~/.cursor/ is a real directory, then:
    #   - folder symlink skills/ -> ~/.agents/skills/
    #   - per-file extension-mapped symlinks for rules/, agents/, commands/
    #   - per-entry symlinks from src/users/<user>/cursor/ (hooks.json, mcp.json, …)
    # -------------------------------------------------------------------------
    symlinkCursorConfig =
      lib.hm.dag.entryAfter
        [
          "symlinkAgentConfig"
          "installAgentSkills"
        ]
        ''
          "${activationBundle}/src/scripts/configs/symlink-cursor-config.sh" \
            "${repoRoot}" "${effectiveUsername}" \
            "${nucleusApps.nucleus-utils}/bin/nucleus-utils"
        '';
  };
}
