# tests/src/nucleus_cloud/cloud-drives-tests.nix: cloud-drives.nix keeps the
# directory provisioning activation, drops resetServiceHealth, and evaluates
# its launchd and systemd units with the strict environment marker.
#
# Run with:
#   nix-instantiate --eval --strict tests/src/nucleus_cloud/cloud-drives-tests.nix
let
  inherit (import ../../lib.nix) assert';

  lib = import <nixpkgs/lib>;
  hmLib = lib // {
    hm = {
      dag = {
        entryAfter = after: body: {
          inherit after body;
        };
      };
    };
  };
  nucleusApps = {
    nucleus = "/nix/store/nucleus";
  };
  fixtureUsers = {
    testuser.cloudDrives = {
      mounts = [
        {
          enable = true;
          id = "drive";
          localPath = "clouds/drive";
          provider = "GoogleDrive";
          remoteName = "gdrive";
        }
      ];
      replicas = [
        {
          enable = true;
          id = "rep";
          localPath = "clouds/rep";
          provider = "GoogleDrive";
        }
      ];
    };
  };
  stubPkgs =
    {
      isDarwin,
      isLinux,
    }:
    {
      stdenv.hostPlatform = {
        inherit
          isDarwin
          isLinux
          ;
      };
    };
  evaluate =
    {
      pkgs,
      users,
    }:
    lib.evalModules {
      specialArgs = {
        lib = hmLib;
        inherit pkgs users;
        inherit nucleusApps;
      };
      modules = [
        ../../../src/nucleus_cloud/cloud-drives.nix
        {
          options.home.username = lib.mkOption {
            type = lib.types.str;
            default = "testuser";
          };
          options.home.homeDirectory = lib.mkOption {
            type = lib.types.str;
            default = "/home/testuser";
          };
          options.home.activation = lib.mkOption {
            type = lib.types.attrsOf lib.types.anything;
            default = { };
          };
          options.nucleus.logging.logDir = lib.mkOption {
            type = lib.types.str;
            default = "/home/testuser/.local/share/nucleus/logs";
          };
          options.nucleus.rclone.configPassEnabled = lib.mkOption {
            type = lib.types.bool;
            default = false;
          };
          options.nucleus.rclone.configPassSecretPath = lib.mkOption {
            type = lib.types.str;
            default = "";
          };
          options.launchd.agents = lib.mkOption {
            type = lib.types.attrsOf lib.types.anything;
            default = { };
          };
          options.systemd.user.services = lib.mkOption {
            type = lib.types.attrsOf lib.types.anything;
            default = { };
          };
          options.systemd.user.timers = lib.mkOption {
            type = lib.types.attrsOf lib.types.anything;
            default = { };
          };
        }
      ];
    };

  evaluated = evaluate {
    pkgs = stubPkgs {
      isDarwin = true;
      isLinux = false;
    };
    users = { };
  };
  darwinEvaluated = evaluate {
    pkgs = stubPkgs {
      isDarwin = true;
      isLinux = false;
    };
    users = fixtureUsers;
  };
  linuxEvaluated = evaluate {
    pkgs = stubPkgs {
      isDarwin = false;
      isLinux = true;
    };
    users = fixtureUsers;
  };

  activation = evaluated.config.home.activation;
  setup = activation.cloudDrivesSetup;
  setupBody = setup.body or "";

  darwinAgents = darwinEvaluated.config.launchd.agents;
  darwinExpectedAgents = builtins.sort builtins.lessThan [
    "cloud-replica-scheduled-sync-rep"
    "local.cloud-mount.drive"
  ];
  darwinAgentConfigs = map (name: darwinAgents.${name}.config) darwinExpectedAgents;

  linuxServices = linuxEvaluated.config.systemd.user.services;
  linuxExpectedServices = builtins.sort builtins.lessThan [
    "cloud-mount-drive"
    "cloud-replica-scheduled-sync-rep"
  ];
  linuxCommands = builtins.concatMap (
    name:
    let
      service = linuxServices.${name}.Service;
    in
    [ service.ExecStart ] ++ (lib.optional (service ? ExecStartPre) service.ExecStartPre)
  ) linuxExpectedServices;

  plainArgs = args: builtins.all (arg: !(lib.hasInfix "/usr/bin/env" arg)) args;
  plainCommand = command: !(lib.hasInfix "/usr/bin/env" command);

  tests = [
    (assert' (!(activation ? resetServiceHealth)) "cloud-drives.nix must not define resetServiceHealth")
    (assert' (activation ? cloudDrivesSetup) "cloud-drives.nix must keep cloudDrivesSetup")
    (assert' (hmLib.hasInfix "cloud provision-directories" setupBody) "cloudDrivesSetup must keep cloud drive directory provisioning")
    (assert' (
      builtins.attrNames darwinAgents == darwinExpectedAgents
    ) "cloud-drives must define the expected macOS launchd agents")
    (assert' (builtins.all (
      cfg: cfg.EnvironmentVariables.NUCLEUS_NONINTERACTIVE == "1"
    ) darwinAgentConfigs) "cloud-drives macOS launchd agents must mark strict mode")
    (assert' (builtins.all (
      cfg: plainArgs cfg.ProgramArguments
    ) darwinAgentConfigs) "cloud-drives macOS launchd agent commands must not hardcode /usr/bin/env")
    (assert' (
      builtins.attrNames linuxServices == linuxExpectedServices
    ) "cloud-drives must define the expected Linux systemd user services")
    (assert' (builtins.all (
      name: builtins.elem "NUCLEUS_NONINTERACTIVE=1" linuxServices.${name}.Service.Environment
    ) linuxExpectedServices) "cloud-drives Linux systemd user services must mark strict mode")
    (assert' (builtins.all plainCommand linuxCommands) "cloud-drives Linux systemd user service commands must not hardcode /usr/bin/env")
  ];
in
builtins.seq (builtins.deepSeq tests null) {
  success = true;
  testCount = builtins.length tests;
  message = "cloud drives activation evaluation tests passed";
}
