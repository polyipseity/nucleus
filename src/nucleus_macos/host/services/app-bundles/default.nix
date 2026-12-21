# src/nucleus_macos/host/services/app-bundles/default.nix: macOS App bundles deployed via LaunchServices.
#
# WHY: home.activation, not home.file. LaunchServices does not follow symlinks
# when it discovers Service provider bundles, so a home.file symlink into the
# store is invisible to it. Required Method 2 (read-only) case; see
# .agents/instructions/app-config-policy.instructions.md.
{
  lib,
  nucleusApps,
  mkPresentationModes,
  ...
}:
let
  # Empty for now: every active service uses an Automator .workflow bundle.
  # Sorting policy: alphabetically by appDir (when list is non-empty).
  currentNucleusAppBundles = [ ];
in
{
  # manual.md is deployed via home.file in automator-workflows/default.nix, where
  # the consuming workflow lives.

  # WHY: after macosDeployAutomatorWorkflows, not just linkGeneration.
  #   That step rewrites the whole NSServicesStatus dictionary, because
  #   `defaults -dict-add` rejects old-style plist array syntax at parse time
  #   and so cannot merge those keys. The whole-dict write erases every other
  #   entry, so the app-bundle entries have to be re-added with `-dict-add`
  #   afterwards. Siblings default to linkGeneration, where the attribute-name
  #   tie-break orders this correctly.
  home.activation.macosDeployAppBundles =
    lib.hm.dag.entryAfter [ "linkGeneration" "macosDeployAutomatorWorkflows" ]
      ''
        "${nucleusApps.nucleus}/bin/nucleus" apply internal macos deploy_app_bundles \
          '${
            builtins.toJSON (
              map (svc: {
                inherit (svc)
                  appDir
                  bundleId
                  menuItem
                  message
                  ;
                source = "${svc.source}";
                presentationModesDict = mkPresentationModes svc.presentationModes;
              }) currentNucleusAppBundles
            )
          }'
      '';
}
