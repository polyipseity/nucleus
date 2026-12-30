# macOS-only activation hooks and LaunchAgents.
{
  config,
  lib,
  pkgs,
  repoRoot,
  username,
  users ? null,
  hostName,
  nucleusApps,
  mac-app-util,
  ...
}:
let
  overlay = (import ../../nucleus/users/overlay.nix { inherit lib; }).mkUserOverlay {
    effectiveUsername = config.home.username;
    inherit repoRoot;
  };

  linearmouseConfigFile = overlay.selectFile "linearmouse" "linearmouse.json";

  liveICloudDownloads = "${config.home.homeDirectory}/Library/Mobile Documents/com~apple~CloudDocs/Downloads";

  finderSidebar = import ./finder-sidebar.nix { inherit config lib pkgs; };

  # macOS LaunchAgents, imported as a fragment and merged into the
  # isDarwin-guarded config below.
  launchdAgents = import ./launchd-agents.nix {
    inherit
      config
      lib
      pkgs
      repoRoot
      username
      nucleusApps
      users
      hostName
      ;
  };

  managedPaths = import ../../nucleus/config/managed-paths.nix { inherit pkgs; };
  envVars = import ../../nucleus/config/env-secrets.nix {
    inherit
      config
      pkgs
      lib
      username
      hostName
      ;
  };

  mkManagedDedupSet =
    prefix:
    builtins.concatStringsSep ":" (
      map (p: "${prefix}/${p}") (
        managedPaths.pathComponents.prepend ++ managedPaths.pathComponents.append
      )
    );

  chromeUTIs = [
    "public.html"
    "public.xhtml"
  ];

  kekaUTIs = [
    "public.zip-archive"
    "com.rarlab.rar-archive"
  ];

  vlcUTIs = [
    "public.movie"
    "public.video"
    "public.audio"
    "public.audiovisual-content"
    "public.mp3"
    "public.mpeg"
    "public.mpeg-4"
    "public.mpeg-2-video"
    "public.mpeg-2-transport-stream"
    "com.apple.quicktime-movie"
    "com.apple.m4a-audio"
    "com.apple.m4v-video"
    "public.avi"
    "public.3gpp"
    "public.3gpp2"
    "org.xiph.flac"
    "org.matroska.mka"
    "org.matroska.mkv"
    "org.videolan.webm"
    "org.xiph.ogg-audio"
    "org.xiph.ogg-video"
    "org.xiph.opus"
    "com.microsoft.advanced-systems-format"
    "com.real.realaudio"
    "com.real.realmedia"
    "public.dv-movie"
    "org.smpte.mxf"
    "public.flc-animation"
    "public.aiff-audio"
    "com.microsoft.waveform-audio"
    "public.aifc-audio"
    "com.apple.coreaudio-format"
    "public.m3u-playlist"
    "public.pls-playlist"
  ];

  dutiBin = "${pkgs.duti}/bin/duti";

  # Periodic heartbeat script for the BetterDisplay virtual screen. The Nix
  # store path keeps the LaunchAgent ProgramArguments stable across home-manager
  # generations, and set +e makes every operation soft-fail so launchd never
  # throttles the agent.
  sanitizeICloudManagedRoots =
    roots:
    let
      normalizeRoot = root: lib.removeSuffix "/." root;
      normalizedRoots = map normalizeRoot roots;
      mobileDocumentsRoots = builtins.filter (
        root: root != "Library/Mobile Documents" && lib.hasPrefix "Library/Mobile Documents/" root
      ) normalizedRoots;
    in
    if mobileDocumentsRoots != [ ] then
      mobileDocumentsRoots
    else
      [ "Library/Mobile Documents/com~apple~CloudDocs" ];

  icloudExcludedDirsJson = builtins.toJSON (
    let
      effectiveUsers = if users != null then users else { };
      currentUser = config.home.username;
    in
    if
      builtins.hasAttr currentUser effectiveUsers
      && builtins.hasAttr "iCloudExclusions" effectiveUsers.${currentUser}
      && builtins.hasAttr "excludedDirNames" effectiveUsers.${currentUser}.iCloudExclusions
    then
      effectiveUsers.${currentUser}.iCloudExclusions.excludedDirNames
    else
      [ ]
  );

  icloudManagedRootsJson = builtins.toJSON (
    let
      effectiveUsers = if users != null then users else { };
      currentUser = config.home.username;
    in
    if
      builtins.hasAttr currentUser effectiveUsers
      && builtins.hasAttr "iCloudExclusions" effectiveUsers.${currentUser}
      && builtins.hasAttr "managedRoots" effectiveUsers.${currentUser}.iCloudExclusions
    then
      sanitizeICloudManagedRoots effectiveUsers.${currentUser}.iCloudExclusions.managedRoots
    else
      sanitizeICloudManagedRoots [ ]
  );

  # WHY pythonModules: the activation steps live in src/nucleus_macos and
  # import from the bundle's own src/ tree, so every package their import
  # closure reaches is copied beside the scripts; the list stays import-closed
  # (tests/test_package_registration.py).
  activationBundle = pkgs.callPackage ../../nucleus/config/script-tree.nix {
    pythonModules = [
      "nucleus"
      "nucleus_cloud"
      "nucleus_integrations"
      "nucleus_logs"
      "nucleus_macos"
      "nucleus_svc"
    ];
  };

  # WHY the store interpreter, not a PATH lookup: Home Manager activation keeps
  # only /usr/bin on PATH, and /usr/bin/python3 needs Command Line Tools, which
  # this host deliberately does not install.
  macosStep =
    module: args:
    "PYTHONPATH=${lib.escapeShellArg "${activationBundle}/src"} "
    + "${lib.escapeShellArg "${pkgs.python3}/bin/python"} -m nucleus_macos ${module}"
    + lib.optionalString (args != [ ]) (" " + lib.concatStringsSep " " args);
in
lib.mkIf pkgs.stdenv.hostPlatform.isDarwin {
  home.packages = [
    pkgs.mysides
  ];

  launchd.agents = launchdAgents.launchd.agents;

  home.file = {
    "Downloads/iCloud".source = config.lib.file.mkOutOfStoreSymlink liveICloudDownloads;
  };

  home.activation.macosUnprotectIcloudDownloadsSymlink =
    lib.hm.dag.entryBefore [ "linkGeneration" ]
      ''
        "${nucleusApps.nucleus}/bin/nucleus" utils symlinks unprotect "macos.nix" "$HOME/Downloads/iCloud"
      '';

  home.activation.macosProtectIcloudDownloadsSymlink = lib.hm.dag.entryAfter [ "linkGeneration" ] ''
    "${nucleusApps.nucleus}/bin/nucleus" utils symlinks protect "macos.nix" "$HOME/Downloads/iCloud"
  '';

  home.activation = {
    macosConfigureDisplayResolutions = lib.hm.dag.entryAfter [ "macosConfigureHeadlessDisplay" ] ''
      ${macosStep "display_resolutions" [ ]}
    '';

    macosConfigureInputConfig = lib.hm.dag.entryAfter [ "writeBoundary" ] ''
      ${macosStep "input_config" [ ]}
    '';

    macosReloadUserPreferenceState = lib.hm.dag.entryAfter [ "macosConfigureInputConfig" ] ''
      ${macosStep "reload_user_preferences" [ ]}
    '';

    # linearmouse-config
    # check-suppress:config-method: method 1 (writable symlink) -- repo changes take effect without rebuild.
    # Creates out-of-store symlinks for LinearMouse's runtime config files
    # pointing into the live checkout. The step receives the repo-relative path
    # and resolves the repository root at activation time, so the link never
    # names a store snapshot and survives repo relocations and rebuilds.
    # check-suppress:config-method: method 1 (writable symlink) -- linearmouse/linearmouse.json is symlinked by the macosConfigureLinearmouse step (nucleus_macos.linearmouse)
    macosConfigureLinearmouse = lib.hm.dag.entryAfter [ "linkGeneration" ] ''
      ${macosStep "linearmouse" [
        (lib.escapeShellArg "${overlay.toRepoRelPath linearmouseConfigFile}")
      ]}
    '';

    macosConfigureLaunchServices = lib.hm.dag.entryAfter [ "linkGeneration" ] ''
      ${macosStep "launch_services" [
        (lib.escapeShellArg "${dutiBin}")
        (lib.escapeShellArg (
          builtins.toJSON [
            {
              bundle_id = "com.google.chrome";
              utis = chromeUTIs;
            }
            {
              bundle_id = "com.aone.keka";
              utis = kekaUTIs;
            }
            {
              bundle_id = "org.videolan.vlc";
              utis = vlcUTIs;
            }
          ]
        ))
      ]}
    '';

    # raycast-aliases
    # Raycast currently does not expose a dedicated language toggle for app-name
    # matching. On non-English macOS installations, localized display names can
    # therefore make English queries miss built-in apps.
    # Mitigation: publish a managed set of English-named .app symlink aliases
    # under ~/Applications/Nucleus App Aliases so Spotlight/Raycast can index
    # additional English tokens without changing the system UI language.
    macosInstallRaycastAliases = lib.hm.dag.entryAfter [ "macosConfigureLaunchServices" ] ''
      ${macosStep "raycast" [ ]}
    '';

    # mac-app-util trampolines
    # WHY not the HM module: sync-trampolines only processes .app bundles in
    # ~/Applications/Home Manager Apps/, and Homebrew binaries are not bundles.
    # Source: https://github.com/hraban/mac-app-util
    macosCreateAppTrampolines = lib.hm.dag.entryAfter [ "macosInstallRaycastAliases" ] ''
      _trampoline_dir="${config.home.homeDirectory}/Applications/Nucleus App Aliases"
      _mac_app_util="${mac-app-util.packages.${pkgs.stdenv.system}.default}/bin/mac-app-util"

      for _bin in "/opt/homebrew/bin/krokiet" "/opt/homebrew/bin/czkawka_gui"; do
        [ -x "$_bin" ] || continue
        _name="$(basename "$_bin")"
        "$_mac_app_util" mktrampoline "$_bin" "$_trampoline_dir/$_name.app"
      done
    '';

    # nightlight
    # Enables the macOS Night Shift schedule via the nightlight CLI tool and
    # applies a colour temperature of 50 % (roughly 4000 K).  Immediately
    # activates or deactivates the filter based on the current hour so the
    # display is always in the correct state right after an activation.
    # Schedule: 18:00 → 06:00 (nightlight schedule start uses default times).
    # No-op if nightlight is not installed.
    # Source: https://github.com/smudge/nightlight
    macosInstallNightlight = lib.hm.dag.entryAfter [ "linkGeneration" ] ''
      ${macosStep "install_nightlight" [ ]}
    '';

    # macosConfigureIcloudExclusions
    # Marks matching directories with the com.apple.fileprovider .ignore#P xattr
    # so they stay out of iCloud sync.
    # Scope guard: roots come from the src/users/ registry, evaluation discards
    # anything outside Library/Mobile Documents, recursion stays inside those
    # directories, and find -prune keeps the scan fast. Names come from
    # src/users/.
    # Source: https://developer.apple.com/documentation/fileprovider
    macosConfigureIcloudExclusions = lib.hm.dag.entryAfter [ "cloudDrivesSetup" ] ''
      ${macosStep "icloud_exclusions" [
        (lib.escapeShellArg "${pkgs.jq}/bin/jq")
        (lib.escapeShellArg "${pkgs.findutils}/bin/find")
        (lib.escapeShellArg icloudExcludedDirsJson)
        (lib.escapeShellArg icloudManagedRootsJson)
      ]}
    '';

    # macosCheckPrivacyPermissions
    # Probe a privacy-gated domain, print the FDA guide when the probe hits
    # permission text, and continue either way so ungated settings still
    # converge in the same run.
    macosCheckPrivacyPermissions = lib.hm.dag.entryAfter [ "writeBoundary" ] ''
      ${macosStep "preflight_privacy" [ (lib.escapeShellArg repoRoot) ]}
    '';

    # WHY separate from ~/dev: the directory is cross-host provisioning state,
    # while the macOS-only cleanup and indexing steps are session-side work.
    ensureDevDirectory = lib.hm.dag.entryAfter [ "writeBoundary" ] ''
      mkdir -p "$HOME/dev"
    '';

    # WHY separate from ~/dev: a Dock refresh is a UI cache reload, and coupling
    # it to dev-tree work would be fake.
    macosReloadDock = lib.hm.dag.entryAfter [ "writeBoundary" ] ''
      ${macosStep "reload_dock" [ ]}
    '';

    macosConfigureFinderSidebar = lib.hm.dag.entryAfter [ "writeBoundary" ] ''
      ${macosStep "finder_sidebar" [
        (lib.escapeShellArg (builtins.toJSON finderSidebar.finderSidebarManagedFavorites))
        (lib.escapeShellArg "${pkgs.jq}/bin/jq")
        (lib.escapeShellArg "${pkgs.mysides}/bin/mysides")
        (lib.escapeShellArg finderSidebar.finderSidebarExpectedOrder)
        (toString finderSidebar.finderSidebarManagedCount)
      ]}
    '';

    macosRelaunchDesktopServices = lib.hm.dag.entryAfter [ "macosConfigureFinderSidebar" ] ''
      ${macosStep "relaunch_desktop_services" [
        (lib.escapeShellArg (builtins.toJSON finderSidebar.finderSidebarManagedFavorites))
        (lib.escapeShellArg "${pkgs.jq}/bin/jq")
        (lib.escapeShellArg "${pkgs.mysides}/bin/mysides")
      ]}
    '';

    macosVerifyArchivingStack =
      lib.hm.dag.entryAfter [ "macosConfigureLaunchServices" "installPackages" ]
        ''
          "${nucleusApps.nucleus}/bin/nucleus" packages verify-archiving-stack "${pkgs.p7zip}/bin/7z"
        '';

    macosConfigureHeadlessDisplay = lib.hm.dag.entryAfter [ "macosInstallNightlight" ] ''
      ${macosStep "configure_headless_display" [ ]}
    '';

    # macosGenerateSfSymbols
    # WHY generate the SF Symbols list: the committed 10,943-line data file
    # drifted from the installed macOS, and generated data does not belong in
    # the repository. The sf-symbols skill greps the generated file.
    # WHY /usr/bin/plutil: it is a macOS system binary with no nixpkgs
    # attribute (nixpkgs.aarch64-darwin lacks `plutil`), so it is passed as its
    # stable absolute path; grep, sort, and cmp are store paths.
    macosGenerateSfSymbols = lib.hm.dag.entryAfter [ "writeBoundary" ] ''
      ${macosStep "sf_symbols" [
        (lib.escapeShellArg "/usr/bin/plutil")
        (lib.escapeShellArg "${pkgs.gnugrep}/bin/grep")
        (lib.escapeShellArg "${pkgs.coreutils}/bin/sort")
        (lib.escapeShellArg "${pkgs.diffutils}/bin/cmp")
      ]}
    '';
  };

  # WHY terminal-activations (last resort): Full Disk Access is lost inside the
  # sudo process tree of darwin-rebuild switch, so these run in the user's
  # terminal context where the TCC grant is inherited.
  nucleus.terminalActivations = {
    macos-configure-passwords-defaults = {
      # WHY terminal-activations (last resort): the PassKit daemon reverts writes
      # made during darwin-rebuild switch, so the .policy domain values only
      # persist from a live user-terminal context.
      command = macosStep "passwords_defaults" [ ];
      order = 55;
    };
    macos-configure-safari-defaults = {
      command = macosStep "safari_defaults" [ ];
      order = 50;
    };
    macos-configure-universal-access = {
      command = macosStep "universal_access" [ ];
      order = 20;
    };
  };

  # gui-env-path
  # Single activation-time mechanism for macOS GUI environment variables:
  # launchctl setenv PATH with dedup, launchctl setenv for every non-PATH var
  # from env-secrets (EDITOR, OLLAMA_HOST, and so on), and sudo launchctl config
  # user path for the persistent per-user LaunchServices PATH.
  # KNOWN BROKEN: nix-darwin issue 1080. `launchctl config` is unreliable on
  # many macOS versions, so .app bundles launched via LaunchServices fall back
  # to the default PATH.
  # NUCLEUS_REPO_ROOT is resolved from the system repo-root file at runtime,
  # not set via launchctl (the env var was removed from the catalog in commit
  # 01ebf5e8 to prevent Nix store path poisoning).
  # The gui-env LaunchAgent (below) provides login-time coverage before the
  # first activation runs.
  home.activation.macosGuiEnvPath = lib.hm.dag.entryAfter [ "setupLaunchAgents" ] ''
    ${macosStep "gui_env" [
      (lib.escapeShellArg managedPaths.toShellPrependPath)
      (lib.escapeShellArg managedPaths.toShellAppendPath)
      (lib.escapeShellArg (mkManagedDedupSet config.home.homeDirectory))
      (lib.escapeShellArg envVars.macBookAllVars)
      (lib.escapeShellArg (managedPaths.toLaunchctlConfigPath config.home.homeDirectory))
    ]}
  '';

}
