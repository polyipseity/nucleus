# src/nucleus_macos/host/activation.nix - nix-darwin system activation hooks for the MacBook.
#
# All scripts run as root during `darwin-rebuild switch`.
#
# WHY postActivation.text and not custom script names: nix-darwin's
# activation-scripts.nix (rev 8c62fba) assembles only a fixed hardcoded list of
# named scripts into the activate binary, and any other name is silently
# ignored. The user extension points are extraActivation and postActivation.
{
  config,
  lib,
  pkgs,
  nucleusApps,
  ...
}:
let
  servicesJSON = builtins.fromJSON (builtins.readFile ../../nucleus_svc/services.json);

  macosServices = lib.filterAttrs (
    _: svc: svc ? hosts.MacBook && svc.hosts.MacBook ? type && svc.hosts.MacBook.type != "omitted"
  ) servicesJSON;

  # WHY `svc.logging` is unguarded: a service that omits the block must fail eval
  # loudly, not be silently skipped and crash launchd with EX_CONFIG 78.
  # `dirs` is optional, so only that level is guarded.
  systemLogDirs = lib.unique (
    lib.flatten (
      lib.mapAttrsToList (
        _: svc:
        let
          log = svc.logging;
        in
        (log.dirs or { }).system or [ ]
      ) macosServices
    )
  );

  userLogDirs = lib.unique (
    lib.flatten (
      lib.mapAttrsToList (
        _: svc:
        let
          log = svc.logging;
        in
        (log.dirs or { }).user or [ ]
      ) macosServices
    )
  );

  usersDir = ../../users;
  usersOverlay = builtins.readDir usersDir;
  replicaSyncUserLogDirs = lib.unique (
    lib.flatten (
      map
        (
          userName:
          let
            cloudDrivesPath = "${usersDir}/${userName}/cloud-drives.json";
            cloudDrivesCfg =
              if builtins.pathExists cloudDrivesPath then
                builtins.fromJSON (builtins.readFile cloudDrivesPath)
              else
                { replicas = [ ]; };
            scheduledReplicas = builtins.filter (replica: (replica.fallbackTimer.enable or true)) (
              cloudDrivesCfg.replicas or [ ]
            );
          in
          map (replica: "replica-sync-${replica.id}") scheduledReplicas
        )
        (
          lib.filter (name: usersOverlay.${name} == "directory" && name != "default") (
            builtins.attrNames usersOverlay
          )
        )
    )
  );

  userLogDirsWithReplicas = lib.unique (userLogDirs ++ replicaSyncUserLogDirs);

  chownLogDirs = lib.unique (
    lib.flatten (
      lib.mapAttrsToList (
        _: svc: if svc.hosts.MacBook.runAsUser or false then svc.logging.dirs.system or [ ] else [ ]
      ) macosServices
    )
  );

  macBookUserLogDirSuffix = lib.removePrefix "~/" servicesJSON."$logging".MacBook.logDir;

  # Enhanced apple-sdk, so xcrun shims resolve to nixpkgs tools.
  appleSdkEnhanced = import ../../nucleus_macos/apple-sdk-enhanced.nix { inherit pkgs lib; };

  # Stable SYSTEM-root toolchain links (DEVELOPER_DIR/SDKROOT point here). WHY computed
  # here too: extraActivation converges before homebrew so a brew-bundle abort cannot
  # leave xcode-select and the apple-sdk link diverged; postActivation still converges.
  toolchainLinks = import ../../nucleus/config/toolchain-links.nix { inherit lib pkgs; };
  toolchainTargetsJson = builtins.toJSON (
    builtins.mapAttrs (_name: target: "${target}") (toolchainLinks.linkTargetsFor "MacBook")
  );

  # GUI apps that spawn() tools by name resolve via PATH without xcrun.
  appleSdkTools = import ../../nucleus_macos/apple-sdk-tools.nix { inherit pkgs; };
  symlinkFarmEntries = lib.mapAttrsToList (name: target: [
    name
    target
  ]) appleSdkTools.symlinkFarmTools;

  # The paths and values the activation hooks read as one JSON document;
  # the Nix text stays a trampoline and the steps live in Python.
  pathsJson = builtins.toJSON {
    systemLogDir = config.nucleus.logging.systemLogDir;
    systemLogDirs = systemLogDirs;
    userLogDirs = userLogDirsWithReplicas;
    chownLogDirs = chownLogDirs;
    userLogDirSuffix = macBookUserLogDirSuffix;
    appleSdkEnhanced = "${appleSdkEnhanced}";
    toolchainLinkDir = toString (toolchainLinks.linkDirFor "MacBook");
    toolchainTargetsJson = toolchainTargetsJson;
    symlinkFarmEntries = symlinkFarmEntries;
    commandLineToolsLog = "${config.nucleus.logging.systemLogDir}/command-line-tools.log";
    symlinkFarmLog = "${config.nucleus.logging.systemLogDir}/symlink-farm.log";
  };
  pathsJsonFile = pkgs.writeText "macbook-extra-activation-paths.json" pathsJson;

in
{
  power.sleep.computer = "never";
  power.sleep.display = 1;
  power.sleep.harddisk = "never";
  # WHY no restartAfterPowerFailure: this model and firmware do not support it,
  # and setting it at all fails activation.
  # power.restartAfterPowerFailure = true;  # Keep the comment and keep it disabled.

  # WHY extraActivation keeps its name and a single trampoline: nix-darwin only
  # assembles its fixed activation-script list, and the hook body runs through
  # the nucleus apply internal dispatch without changing the hook name or order.
  # WHY the pre-homebrew steps stay in extraActivation: brew bundle validates the
  # selected developer dir and aborts activation on failure, so xcode-select and
  # the toolchain links must converge before nix-darwin's homebrew phase.
  # WHY the reset runs here: nix-darwin applies its service setup during
  # activation, so the SYSTEM store is re-armed as root before that setup and
  # before the internal extraActivation hook.
  system.activationScripts.extraActivation.text = ''
    NUCLEUS_NONINTERACTIVE=1 "${nucleusApps.nucleus}/bin/nucleus" svc reset-health --system
    "${nucleusApps.nucleus}/bin/nucleus" apply internal extraActivation "${pathsJsonFile}"
  '';

  # WHY lib.mkBefore: it puts these fragments ahead of the home-manager call
  # that nix-darwin appends to postActivation.text at priority 1000.
  system.activationScripts.postActivation.text = lib.mkBefore ''
    "${nucleusApps.nucleus}/bin/nucleus" apply internal postActivation "${pathsJsonFile}"
  '';
}
