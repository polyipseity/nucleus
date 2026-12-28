# tests/src/nucleus_svc/service-commands-tests.nix: shared service commands
# carry plain nucleus argv; units own the strict environment marker.
#
# Run with:
#   nix-instantiate --eval --strict tests/src/nucleus_svc/service-commands-tests.nix
let
  inherit (import ../../lib.nix) assert';

  lib = import <nixpkgs/lib>;
  nucleusPath = "/nix/store/nucleus";
  commands = import ../../../src/nucleus_svc/service-commands.nix {
    nucleusApps.nucleus = nucleusPath;
  };
  expected = {
    camilladspHeartbeat = [
      "${nucleusPath}/bin/nucleus"
      "svc"
      "daemon"
      "camilladsp-heartbeat"
    ];
    camilladspRun = [
      "${nucleusPath}/bin/nucleus"
      "svc"
      "daemon"
      "camilladsp-run"
    ];
    hermesBackup = [
      "${nucleusPath}/bin/nucleus"
      "utils"
      "hermes-backup"
    ];
    litellmDaemon = [
      "${nucleusPath}/bin/nucleus"
      "svc"
      "daemon"
      "litellm-daemon"
    ];
    rcloneMount = [
      "${nucleusPath}/bin/nucleus"
      "svc"
      "daemon"
      "rclone-mount"
    ];
  };
  names = builtins.attrNames commands;
  tests =
    map (
      name:
      let
        rendered = builtins.concatStringsSep " " commands.${name};
      in
      assert' (
        commands.${name} == expected.${name}
        && !(lib.hasInfix "/usr/bin/env" rendered)
        && !(lib.hasInfix "NUCLEUS_NONINTERACTIVE" rendered)
      ) "service command must be plain nucleus argv: ${name}"
    ) names
    ++ [
      (assert' (
        builtins.sort builtins.lessThan names == builtins.attrNames expected
      ) "service command names must match the expected set")
    ];
in
builtins.seq (builtins.deepSeq tests null) {
  success = true;
  testCount = builtins.length tests;
  message = "service command tests passed";
}
