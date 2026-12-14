# MacBook/activation.nix - nix-darwin system activation hooks for the MacBook.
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
  servicesJSON = builtins.fromJSON (builtins.readFile ../../modules/services.json);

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
  appleSdkEnhanced = import ../../modules/lib/apple-sdk-enhanced.nix { inherit pkgs lib; };

  # Stable SYSTEM-root toolchain links (DEVELOPER_DIR/SDKROOT point here). WHY computed
  # here too: extraActivation converges before homebrew so a brew-bundle abort cannot
  # leave xcode-select and the apple-sdk link diverged; postActivation still converges.
  toolchainLinks = import ../../modules/lib/toolchain-links.nix { inherit lib pkgs; };
  toolchainTargetsJson = builtins.toJSON (
    builtins.mapAttrs (_name: target: "${target}") (toolchainLinks.linkTargetsFor "MacBook")
  );

  # The paths and values the extraActivation hook reads as one JSON document
  # (D77); the Nix text stays a trampoline and the steps live in Python.
  pathsJson = builtins.toJSON {
    systemLogDir = config.nucleus.logging.systemLogDir;
    systemLogDirs = systemLogDirs;
    userLogDirs = userLogDirsWithReplicas;
    chownLogDirs = chownLogDirs;
    userLogDirSuffix = macBookUserLogDirSuffix;
    appleSdkEnhanced = "${appleSdkEnhanced}";
    toolchainLinkDir = toString (toolchainLinks.linkDirFor "MacBook");
    toolchainTargetsJson = toolchainTargetsJson;
  };
  pathsJsonFile = pkgs.writeText "macbook-extra-activation-paths.json" pathsJson;

  # GUI apps that spawn() tools by name resolve via PATH without xcrun.
  appleSdkTools = import ../../modules/lib/apple-sdk-tools.nix { inherit pkgs; };
  symlinkFarmEntries = lib.concatStringsSep " " (
    lib.mapAttrsToList (name: target: "${target}->${name}") appleSdkTools.symlinkFarmTools
  );

in
{
  power.sleep.computer = "never";
  power.sleep.display = 1;
  power.sleep.harddisk = "never";
  # WHY no restartAfterPowerFailure: this model and firmware do not support it,
  # and setting it at all fails activation.
  # power.restartAfterPowerFailure = true;  # Keep the comment and keep it disabled.

  # WHY extraActivation keeps its name and a single trampoline: nix-darwin only
  # assembles its fixed activation-script list, and D100 moves the hook body to
  # nucleus-apply's internal dispatch without changing the hook name or order.
  # WHY the pre-homebrew steps stay in extraActivation: brew bundle validates the
  # selected developer dir and aborts activation on failure, so xcode-select and
  # the toolchain links must converge before nix-darwin's homebrew phase.
  system.activationScripts.extraActivation.text = ''
    exec "${nucleusApps.nucleus-apply}/bin/nucleus-apply" internal extraActivation "${pathsJsonFile}"
  '';

  # WHY lib.mkBefore: it puts these fragments ahead of the home-manager call
  # that nix-darwin appends to postActivation.text at priority 1000.
  system.activationScripts.postActivation.text = lib.mkBefore ''
    # ---- remove-command-line-tools -----------------------------------------------
    "${nucleusApps.nucleus-macos}/bin/nucleus-macos remove_command_line_tools" \
      "${config.nucleus.logging.systemLogDir}/command-line-tools.log"

    # ---- configure-xcode-select --------------------------------------------------
    # WHY xcode-select and not only DEVELOPER_DIR: DEVELOPER_DIR reaches only
    # processes that inherit the shell environment, and rustc and cargo need SDK
    # discovery in launchd services and other non-shell process trees too.
    /usr/bin/xcode-select --switch "${appleSdkEnhanced}"

    # ---- configure-symlink-farm ------------------------------------------------
    # Create/update symlinks in /usr/local/bin for tools that GUI apps resolve
    # via PATH directly (without xcrun).  Only operates on Nix store symlinks
    # and leaves regular files and non-Nix symlinks untouched.
    "${nucleusApps.nucleus-macos}/bin/nucleus-macos" symlink_farm \
      "${symlinkFarmEntries}" \
      "${config.nucleus.logging.systemLogDir}/symlink-farm.log"

    # ---- configure-battery-policy ------------------------------------------------
    "${nucleusApps.nucleus-macos}/bin/nucleus-macos configure_battery_policy"

    # ---- configure-charge-limit --------------------------------------------------
    # WHY the `battery` CLI: it is the only convergent gate for the 80 % cap. The
    # native macOS Charge Limit has no pmset key, no profile payload, and no CLI,
    # so it stays a manual setting (see MANUAL.md).
    "${nucleusApps.nucleus-macos}/bin/nucleus-macos charge_limit"

    # ---- macos-configure-menu-bar-icons --------------------------------------------
    "${nucleusApps.nucleus-macos}/bin/nucleus-macos" menu_bar

    # ---- macos-configure-menu-bar -------------------------------------------------
    # System items have no apps.json entry, so they stay here.
    "${nucleusApps.nucleus-macos}/bin/nucleus-macos configure_menu_bar"

    # ---- configure-ssh-access -----------------------------------------------------
    # Deleting com.apple.access_ssh is what allows all users. When the group is
    # already absent, sshd allows any user subject to AllowUsers/AllowGroups.
    # See System Settings > General > Sharing > Remote Login > (i) > Allow access for.
    if /usr/sbin/dseditgroup -o delete -q com.apple.access_ssh 2>/dev/null; then
      echo "ssh: removed com.apple.access_ssh group; all users can now connect via SSH."
    else
      echo "ssh: com.apple.access_ssh group does not exist (already allowing all users)." >&2
    fi

    # ---- configure-app-autostart ------------------------------------------------
    "${nucleusApps.nucleus-macos}/bin/nucleus-macos" app_autostart
    # ---- configure-linearmouse-preferences --------------------------------------
    "${nucleusApps.nucleus-macos}/bin/nucleus-macos set_linearmouse_prefs"
    # ---- configure-utm-prefs ----------------------------------------------------
    # WHY the app container: the sandboxed prefs survive UTM updates. Runs
    # unconditionally, it is idempotent and harmless when UTM is absent.
    "${nucleusApps.nucleus-macos}/bin/nucleus-macos set_utm_prefs"
    # ---- configure-gimp-scroll-sensitivity ---------------------------------------
    "${nucleusApps.nucleus-macos}/bin/nucleus-macos" configure_gimp_scroll_sensitivity

    # ---- configure-mission-control-spans-displays ----------------------------------
    "${nucleusApps.nucleus-macos}/bin/nucleus-macos configure_mission_control"

    # ---- configure-caps-lock-roman-switch -----------------------------------------
    # WHY: NSGlobalDomain.TISRomanSwitchState is written declaratively by
    # nix-darwin, but already-running processes keep cached HIToolbox state
    # (measured on macOS 26/Darwin 25: defaults=0 and a fresh process sees
    # TISIsRomanSwitchEnabled() == 0, while a running process keeps its stale
    # state). TISSetRomanSwitchState exists but is process-local, and
    # launchctl kickstart -k for com.apple.imklaunchagent,
    # com.apple.TextInputMenuAgent, and com.apple.TextInputSwitcher fails with
    # SIP "Operation not permitted while System Integrity Protection is engaged".
    # The helper calls the private HIToolbox path autostart uses in the console
    # user's GUI session; next-login-only application was rejected by the owner.
    "${nucleusApps.nucleus-macos}/bin/nucleus-macos configure_caps_lock" "0"

    # ---- configure-monitor-color-profile ------------------------------------------
    # WHY the guard: `defaults delete` on a missing domain prints a noisy
    # "Domain not found" that is neither a real failure nor actionable.
    if [ -f /Library/Preferences/com.apple.ColorSync.DeviceCache.plist ]; then
      /usr/bin/defaults delete /Library/Preferences/com.apple.ColorSync.DeviceCache
    fi

    # ---- clear-finder-cache -------------------------------------------------------
    "${nucleusApps.nucleus-macos}/bin/nucleus-macos clear_finder_cache"

    # ---- disable-spotlight -------------------------------------------------------
    "${nucleusApps.nucleus-macos}/bin/nucleus-macos disable_spotlight"

    # ---- launcher -----------------------------------------------------------
    # Pass empty arg to trigger runtime resolution from /dev/console (macOS).
    "${nucleusApps.nucleus-utils}/bin/nucleus-utils" editors launch-nvim ""

    # ---- ensure-camilladsp-log-dir ----------------------------------------------
    # check-suppress:suppression_doc: /dev/console may not exist; guards below handle empty/root.
    _camilladsp_user="/Users/$(/usr/bin/stat -f%Su /dev/console 2>/dev/null || true)"
    if [ -n "$_camilladsp_user" ] && [ "$_camilladsp_user" != "/Users/root" ]; then
      /bin/mkdir -p "$_camilladsp_user/Library/Application Support/nucleus/logs/camilladsp"
    fi

    # ---- verifyNucleusServices ---------------------------------------------------
    # Warn-only: a service that failed to start must not block activation.
    if command -v nucleus-svc >/dev/null 2>&1; then
      if ! nucleus-svc verify; then
        echo "svc: some services are inactive (non-fatal; check journalctl for details)" >&2
      fi
    fi
  '';
}
