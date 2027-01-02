# Shared system-layer defaults for POSIX hosts.
{
  config,
  hostName,
  lib,
  options,
  pkgs,
  nucleusApps,
  repoRoot,
  username,
  ...
}:
let
  hasLaunchdDaemonsOption = options ? launchd && options.launchd ? daemons;
  spacePolicy = import ../config/nix/space-policy.nix;
  nixSpacePolicy = spacePolicy.mkNixSpacePolicy spacePolicy.policy;

  nixStoreSettings = nixSpacePolicy // {
    auto-optimise-store = true;
    experimental-features = [
      "flakes"
      "nix-command"
    ];
    # Substituters live in nix.custom.conf (method 2): nix.enable = false under
    # Determinate Nix on macOS, so nix.settings does not reach them there.
    # Both flags keep rollback and nix-shell working after GC.
    keep-derivations = true;
    keep-outputs = true;
    lazy-trees = true;
    eval-cores = 0;
    # max-free and min-free come from src/nucleus/space-policy.json.
  };

  gitconfigActivation = ''
    # check-suppress:config-method: method 1 (writable symlink) -- per-host file; repo changes take effect without rebuild.
    if [ -f /etc/gitconfig ] && [ ! -L /etc/gitconfig ] && [ ! -e /etc/gitconfig.bak ]; then
      mv /etc/gitconfig /etc/gitconfig.bak
    fi
    ln -sf "${repoRoot}/src/nucleus/config/git/${hostName}.gitconfig" /etc/gitconfig
  '';
in
{
  imports = [ ../../nucleus_gc/gc-options.nix ];

  config = lib.mkMerge [
    {
      nix.settings = nixStoreSettings;
      programs.zsh.enable = true;
    }

    (lib.optionalAttrs (!hasLaunchdDaemonsOption) {
      # WHY: keep local builds (e.g. ffmpeg-full) from saturating interactive
      # work. Both value domains come from the option descriptions for these two
      # options: `batch` is the CPU policy documented for non-interactive tasks,
      # and 7 is the lowest best-effort I/O priority. They replace
      # daemonNiceLevel/daemonIONiceLevel, which nixpkgs declares as removed or
      # renamed options. Those declarations are NixOS only, which is the case this
      # branch runs in. max-jobs and cores stay at defaults (auto); lower them
      # (e.g. max-jobs = 2; cores = 2;) if the machine is still saturated during
      # large builds.
      # ref: nixos/modules/services/system/nix-daemon.nix -- the option descriptions both values come from.
      nix.daemonCPUSchedPolicy = "batch";
      nix.daemonIOSchedPriority = 7;

      # Writable symlink into the repo tree, with a same-folder .bak for any
      # system-owned original replaced the first time.
      # check-suppress:config-method: method 1 (writable symlink) -- symlink; runs as root via nucleus apply.
      system.activationScripts.gitconfig = lib.mkAfter gitconfigActivation;

      nix.gc = {
        # Daily store GC is handled by nucleus-nix-store-gc (activation.nix timer).
        automatic = false;
      };

      nix.optimise = {
        automatic = true;
        dates = [ "03:45" ];
      };
    })

    (lib.optionalAttrs hasLaunchdDaemonsOption {
      system.activationScripts.gitconfig.text = gitconfigActivation;
    })

    (lib.optionalAttrs hasLaunchdDaemonsOption (
      let
        # Shared GC entry points, so every host names the same three commands.
        inherit (import ../../nucleus_gc/gc-activations.nix { inherit nucleusApps; })
          gcWeekly
          logGcSystem
          nixStoreGc
          ;
      in
      {
        # Determinate Nix keeps nix-darwin `nix.enable = false`, so use launchd
        # daemons for equivalent NixOS systemd timer behavior on macOS.
        launchd.daemons.nixStoreGc = {
          serviceConfig = {
            ProgramArguments = [
              "/bin/sh"
              "-c"
              "exec ${nixStoreGc}"
            ];
            EnvironmentVariables = {
              NUCLEUS_NONINTERACTIVE = "1";
              NUCLEUS_GC_EXPIRY = config.modules.gc.expiry;
              NUCLEUS_GC_NIX_EXPIRY = config.modules.gc.nixStoreExpiry;
              NUCLEUS_GC_GENERATIONS_KEEP = toString config.modules.gc.generationsKeep;
              NUCLEUS_GC_SYSTEM_GENERATIONS_KEEP = toString config.modules.gc.systemGenerationsKeep;
            };
            StartCalendarInterval = [
              {
                Hour = 12;
                Minute = 0;
              }
            ];
          };
        };

        launchd.daemons.nixStoreOptimise = {
          serviceConfig = {
            ProgramArguments = [
              "${pkgs.nix}/bin/nix-store"
              "--optimise"
            ];
            StartCalendarInterval = [
              {
                Weekday = 0;
                Hour = 3;
                Minute = 45;
              }
            ];
          };
        };

        # System logs are root-owned, so user-context gc cannot rotate them.
        # Parity with the NixOS systemd timer and the Windows scheduled task.
        launchd.daemons."log-gc-system" = {
          serviceConfig = {
            Label = "local.log-gc-system";
            ProgramArguments = [
              "/bin/sh"
              "-c"
              "exec ${logGcSystem}"
            ];
            EnvironmentVariables = {
              NUCLEUS_NONINTERACTIVE = "1";
              NUCLEUS_LOG_EXPIRY = config.nucleus.logging.rotation.expiry;
            };
            RunAtLoad = false;
            # WHY: StartCalendarInterval is broken on this system: the
            # com.apple.launchd.calendarinterval event channel shows active=0
            # and all StartCalendarInterval daemons have runs=0. StartInterval
            # fires 24h after last run; less predictable but reliable.
            StartInterval = 86400;
          };
        };

        launchd.daemons.gc-weekly = {
          serviceConfig = {
            Label = "local.gc-weekly";
            ProgramArguments = [
              "/bin/sh"
              "-c"
              "exec ${gcWeekly}"
            ];
            EnvironmentVariables = {
              NUCLEUS_NONINTERACTIVE = "1";
              NUCLEUS_GC_EXPIRY = config.modules.gc.expiry;
              NUCLEUS_LOG_EXPIRY = config.nucleus.logging.rotation.expiry;
              NUCLEUS_GC_GENERATIONS_KEEP = toString config.modules.gc.generationsKeep;
              NUCLEUS_USERNAME = username;
            };
            RunAtLoad = false;
            # WHY StartInterval: the weekly sweep runs every seven days because
            # StartCalendarInterval does not fire on this system; see
            # log-gc-system above.
            StartInterval = 7 * 24 * 60 * 60;
          };
        };
      }
    ))
  ];
}
