# tests/src/nucleus_cloud/cloud-drives-tests.nix: evaluating cloud-drives.nix no
# longer defines resetServiceHealth, while directory provisioning remains.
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
  evaluated = lib.evalModules {
    specialArgs = {
      lib = hmLib;
      nucleusApps = {
        nucleus = "/nix/store/nucleus";
      };
      users = { };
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

  activation = evaluated.config.home.activation;
  setup = activation.cloudDrivesSetup;
  setupBody = setup.body or "";

  tests = [
    (assert' (!(activation ? resetServiceHealth)) "cloud-drives.nix must not define resetServiceHealth")
    (assert' (activation ? cloudDrivesSetup) "cloud-drives.nix must keep cloudDrivesSetup")
    (assert' (hmLib.hasInfix "cloud provision-directories" setupBody) "cloudDrivesSetup must keep cloud drive directory provisioning")
  ];
in
builtins.seq (builtins.deepSeq tests null) {
  success = true;
  testCount = builtins.length tests;
  message = "cloud drives activation evaluation tests passed";
}
