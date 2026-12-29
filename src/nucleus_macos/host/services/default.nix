# src/nucleus_macos/host/services/default.nix - shared daemon cache flush that runs after both the
# Automator workflow and App bundle sub-modules deploy, so NSServicesStatus and
# LaunchServices changes take effect in one activation.
#
# Sorting policy: both sub-modules keep their entry lists by hand, no automatic
# re-sorting. currentNucleusAppBundles is alphabetical by appDir;
# currentNucleusWorkflows is alphabetical by entry name with the 5 Optimize PDF
# presets grouped and numbered quality-descending so bundle directory names sort
# correctly. Same convention on NixOS and Windows.
{ lib, pkgs, ... }:
let
  # WHY pythonModules: the services step imports from the bundle's own src/
  # tree, so every package its import closure reaches is copied beside it; the
  # list stays import-closed (tests/test_package_registration.py).
  activationBundle = pkgs.callPackage ../../../nucleus/config/script-tree.nix {
    pythonModules = [
      "nucleus"
      "nucleus_cloud"
      "nucleus_integrations"
      "nucleus_logs"
      "nucleus_macos"
      "nucleus_svc"
    ];
  };
  # Generate a plist <dict> from an attribute set of booleans.
  # Used to build NSServicesStatus presentation_modes values.
  mkPresentationModes =
    modes:
    let
      boolStr = v: if v then "true" else "false";
      entries = lib.mapAttrsToList (name: value: "<key>${name}</key><${boolStr value}/>") modes;
    in
    "<dict>${builtins.concatStringsSep "" entries}</dict>";
in
{
  imports = [
    ./automator-workflows
    ./app-bundles
  ];

  # Inject shared helpers into sub-modules.
  _module.args = { inherit mkPresentationModes; };

  # Runs after both sub-modules deploy, including the forced pbs rescan that
  # makes renamed or pruned workflows visible without a logout.
  # WHY the store interpreter: Home Manager activation keeps only /usr/bin on
  # PATH, and the step imports nucleus_macos and nucleus.core from the bundle's
  # src/ tree.
  home.activation.macosFlushServicesCache =
    lib.hm.dag.entryAfter [ "macosDeployAutomatorWorkflows" "macosDeployAppBundles" ]
      ''
        PYTHONPATH=${lib.escapeShellArg "${activationBundle}/src"} \
          ${lib.escapeShellArg "${pkgs.python3}/bin/python"} -m nucleus_macos services_menu \
          "/System/Library/CoreServices/pbs" \
          "/bin/launchctl" \
          "/usr/bin/sudo"
      '';
}
