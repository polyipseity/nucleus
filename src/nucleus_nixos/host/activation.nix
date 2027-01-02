# src/nucleus_nixos/host/activation.nix - NixOS system activation hooks for the generic Linux host.
# Every script runs during nixos-rebuild switch as root.
{
  config,
  lib,
  pkgs,
  username,
  nucleusApps,
  ...
}:
let
  servicesJSON = builtins.fromJSON (builtins.readFile ../../nucleus_svc/services.json);
  linuxServices = lib.filterAttrs (
    _: svc: svc ? hosts.NixOS && svc.hosts.NixOS ? type && svc.hosts.NixOS.type != "omitted"
  ) servicesJSON;
  # NOTE: `svc.logging` is read unguarded so a service that omits its `logging`
  # block fails Nix eval loudly instead of being silently skipped.  Only the
  # inner `dirs` level is guarded, since services with no log files omit it.
  linuxSystemLogDirs = lib.unique (
    lib.flatten (
      lib.mapAttrsToList (
        _: svc:
        let
          log = svc.logging;
        in
        (log.dirs or { }).system or [ ]
      ) linuxServices
    )
  );
  # User log dirs are provisioned too and chowned to the service user, since this
  # activation runs as root.  Without it every service that writes a log file
  # would create the dir in its own unit; macOS and Windows provision from the
  # registry.
  linuxUserLogDirs = lib.unique (
    lib.flatten (
      lib.mapAttrsToList (
        _: svc:
        let
          log = svc.logging;
        in
        (log.dirs or { }).user or [ ]
      ) linuxServices
    )
  );
  # Bundle services.json into the nix store so the systemd watchdog reads it
  # without NUCLEUS_REPO_ROOT, like the macOS launchd watchdog.
  servicesJson = import ../../nucleus_svc/services-json-path.nix { };

  userHome = config.users.users.${username}.home;
  userGroup = config.users.users.${username}.group;
  nvimProfileDir = config.home-manager.users.${username}.home.profileDirectory;

  # The paths and values the NixOS activation hooks read as one JSON document;
  # each Nix script stays a trampoline and the steps live in Python.
  pathsJson = builtins.toJSON {
    systemLogDir = config.nucleus.logging.systemLogDir;
    systemLogDirs = linuxSystemLogDirs;
    userLogDirs = linuxUserLogDirs;
    chownLogDirs = [ ];
    userLogDir = config.nucleus.logging.logDir;
    userHome = userHome;
    username = username;
    userGroup = userGroup;
    nvimProfileDir = nvimProfileDir;
  };
  pathsJsonFile = pkgs.writeText "nixos-activation-paths.json" pathsJson;

  inherit (import ../../nucleus_gc/gc-activations.nix { inherit nucleusApps; })
    gcWeekly
    logGcSystem
    logGcUser
    nixStoreGc
    ;
in
{
  # nixosLaunchNvim
  # Deterministic symlink at /etc/nucleus/bin/nvim for vscode-neovim, which does
  # not expand ${userHome} or ~.  The target comes from the home-manager profile
  # directory, so no username is hardcoded (matching useUserPackages = true).
  system.activationScripts.nixosLaunchNvim = lib.mkAfter ''
    NUCLEUS_NONINTERACTIVE=1 "${nucleusApps.nucleus}/bin/nucleus" apply internal nixosLaunchNvim "${pathsJsonFile}"
  '';

  # nixosNucleusRootSymlinks
  # Create the physical conventional dirs plus root->conventional symlinks
  # BEFORE the log-dirs step, so `mkdir -p <root>/logs` resolves through the symlink
  # into the physical target (e.g. /var/log/nucleus).  Also creates the ~/.nucleus
  # hub for the managed user.  Only activation creates these; services reference
  # root paths only.  All nucleus config lives in the USER root
  # (~/.local/share/nucleus), with no legacy config location.
  system.activationScripts.nixosNucleusRootSymlinks = lib.mkBefore ''
    NUCLEUS_NONINTERACTIVE=1 "${nucleusApps.nucleus}/bin/nucleus" apply internal nixosNucleusRootSymlinks "${pathsJsonFile}"
  '';

  # nixosResetServiceHealth
  # Clear the SYSTEM health store as root after the root symlinks resolve.  The
  # command runs as root and calls the shared reset operation with no sudo.
  system.activationScripts.nixosResetServiceHealth = lib.mkAfter ''
    NUCLEUS_NONINTERACTIVE=1 "${nucleusApps.nucleus}/bin/nucleus" svc reset-health --system
  '';

  # nixosEnsureLogDirs
  # Create the system and user log directories for every nucleus systemd service
  # before it starts, chowning user dirs to the service user.
  # WHY: imperative, because it must run AFTER the root symlinks resolve and Nix
  # activation order is alphabetical, not dependency-based.  systemd
  # LogsDirectory creates under /var/log/ (wrong path; nucleus logs live in
  # /var/lib/nucleus/logs/) and StateDirectory creates under /var/lib/ but cannot
  # make nested paths like nucleus/logs/<subdir>.
  system.activationScripts.nixosEnsureLogDirs = lib.mkAfter ''
    NUCLEUS_NONINTERACTIVE=1 "${nucleusApps.nucleus}/bin/nucleus" apply internal nixosEnsureLogDirs "${pathsJsonFile}"
  '';

  # System-scope service watchdog for stuck nucleus services, internal 300s sleep
  # loop.  --scope system keeps this root service to system-domain units; a root
  # process has no user manager, so user-domain coverage is a separate unit.
  systemd.services."nucleus-service-watchdog" = {
    description = "Nucleus service watchdog — restart stuck services";
    environment.NUCLEUS_SERVICES_JSON = "${servicesJson}";
    environment.NUCLEUS_NONINTERACTIVE = "1";
    script = "exec ${nucleusApps.nucleus}/bin/nucleus svc daemon watchdog --scope system";
    serviceConfig = {
      Restart = "always";
      Type = "simple";
    };
    wantedBy = [ "multi-user.target" ];
  };

  # User-scope watchdog, in the user's own systemd manager so `systemctl --user`
  # resolves; a root process has no user manager and would log a false restart.
  systemd.user.services."nucleus-service-watchdog-user" = {
    description = "Nucleus user service watchdog — restart stuck user services";
    environment.NUCLEUS_SERVICES_JSON = "${servicesJson}";
    environment.NUCLEUS_NONINTERACTIVE = "1";
    serviceConfig = {
      Type = "simple";
      Restart = "always";
      ExecStart = "${nucleusApps.nucleus}/bin/nucleus svc daemon watchdog --scope user";
    };
    wantedBy = [ "default.target" ];
  };

  # Daily system log rotation.  Root, because user-context gc cannot write
  # root-owned service logs.
  systemd.services."nucleus-log-gc-system" = {
    description = "Daily system log rotation for nucleus services";
    serviceConfig = {
      Type = "oneshot";
      ExecStart = "${logGcSystem}";
      Environment = [
        "NUCLEUS_NONINTERACTIVE=1"
        "NUCLEUS_LOG_EXPIRY=${config.nucleus.logging.rotation.expiry}"
      ];
    };
  };

  systemd.timers."nucleus-log-gc-system" = {
    description = "Daily system log rotation timer";
    timerConfig = {
      OnCalendar = "12:00:00";
      Persistent = true;
    };
    wantedBy = [ "timers.target" ];
  };

  # Daily user log rotation, as the user rather than root.
  systemd.user.services."nucleus-log-gc-user" = {
    description = "Daily user log rotation for nucleus services";
    serviceConfig = {
      Type = "oneshot";
      ExecStart = "${logGcUser}";
      Environment = [
        "NUCLEUS_NONINTERACTIVE=1"
        "NUCLEUS_LOG_EXPIRY=${config.nucleus.logging.rotation.expiry}"
      ];
    };
  };

  systemd.user.timers."nucleus-log-gc-user" = {
    description = "Daily user log rotation timer";
    timerConfig = {
      OnCalendar = "12:00:00";
      Persistent = true;
    };
    wantedBy = [ "timers.target" ];
  };

  # Daily Nix store GC: intersection generation prune plus collect-garbage.
  systemd.services."nucleus-nix-store-gc" = {
    description = "Daily Nix store garbage collection";
    serviceConfig = {
      Type = "oneshot";
      ExecStart = "${nixStoreGc}";
      Environment = [
        "NUCLEUS_NONINTERACTIVE=1"
        "NUCLEUS_GC_EXPIRY=${config.modules.gc.expiry}"
        "NUCLEUS_GC_NIX_EXPIRY=${config.modules.gc.nixStoreExpiry}"
        "NUCLEUS_GC_GENERATIONS_KEEP=${toString config.modules.gc.generationsKeep}"
        "NUCLEUS_GC_SYSTEM_GENERATIONS_KEEP=${toString config.modules.gc.systemGenerationsKeep}"
      ];
    };
  };

  systemd.timers."nucleus-nix-store-gc" = {
    description = "Daily Nix store garbage collection timer";
    timerConfig = {
      OnCalendar = "12:00:00";
      Persistent = true;
    };
    wantedBy = [ "timers.target" ];
  };

  # Weekly sweep service as root, with the user steps rerun via sudo -u; the
  # shared gcWeekly command disables the steps owned by the daily jobs.
  systemd.services."nucleus-gc-weekly" = {
    description = "Weekly garbage collection for the steps not owned by daily jobs";
    serviceConfig = {
      Type = "oneshot";
      ExecStart = "${gcWeekly}";
      Environment = [
        "NUCLEUS_NONINTERACTIVE=1"
        "NUCLEUS_GC_EXPIRY=${config.modules.gc.expiry}"
        "NUCLEUS_LOG_EXPIRY=${config.nucleus.logging.rotation.expiry}"
        "NUCLEUS_GC_GENERATIONS_KEEP=${toString config.modules.gc.generationsKeep}"
        "NUCLEUS_USERNAME=${username}"
      ];
    };
  };

  systemd.timers."nucleus-gc-weekly" = {
    description = "Weekly garbage collection timer";
    timerConfig = {
      OnCalendar = "Sun *-*-* 12:00:00";
      Persistent = true;
    };
    wantedBy = [ "timers.target" ];
  };

  # nixosVerifyNucleusServices
  # Warn-only check that every managed service runs after activation: a service
  # that fails to start should not block activation, but the warning surfaces it
  # for post-apply investigation.
  system.activationScripts.nixosVerifyNucleusServices = lib.mkAfter ''
    NUCLEUS_NONINTERACTIVE=1 "${nucleusApps.nucleus}/bin/nucleus" apply internal nixosVerifyNucleusServices "${pathsJsonFile}"
  '';
}
