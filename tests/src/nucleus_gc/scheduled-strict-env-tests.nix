# tests/src/nucleus_gc/scheduled-strict-env-tests.nix: scheduled, activation,
# and service-manager surfaces carry the strict environment marker while using
# plain nucleus commands.
#
# Run with:
#   nix-instantiate --eval --strict tests/src/nucleus_gc/scheduled-strict-env-tests.nix
let
  inherit (import ../../lib.nix) assert';

  lib = import <nixpkgs/lib>;
  read = path: builtins.readFile (toString ../../.. + "/" + path);
  posix = read "src/nucleus/posix/base.nix";
  launchd = read "src/nucleus_macos/platform/launchd-agents.nix";
  macosWatchdog = read "src/nucleus_macos/host/service-watchdog.nix";
  macosActivation = read "src/nucleus_macos/host/activation.nix";
  macosHostAi = read "src/nucleus_macos/host/ai.nix";
  macosHostCamilladsp = read "src/nucleus_macos/host/camilladsp.nix";
  nixosPlatform = read "src/nucleus_nixos/platform/default.nix";
  nixosHostAi = read "src/nucleus_nixos/host/ai.nix";
  nixosHostCamilladsp = read "src/nucleus_nixos/host/camilladsp.nix";
  cloudDrives = read "src/nucleus_cloud/cloud-drives.nix";
  tests = [
    (assert' (lib.hasInfix "NUCLEUS_NONINTERACTIVE = \"1\"" posix) "posix launchd daemons lack strict env")
    (assert' (lib.hasInfix "NUCLEUS_NONINTERACTIVE = \"1\"" launchd) "macOS launchd agents lack strict env")
    (assert' (lib.hasInfix "NUCLEUS_NONINTERACTIVE = \"1\"" macosWatchdog) "macOS watchdog daemon lacks strict env")
    (assert' (lib.hasInfix "NUCLEUS_NONINTERACTIVE=1 \"\${nucleusApps.nucleus}/bin/nucleus\" svc reset-health --system" macosActivation) "macOS activation reset lacks strict env")
    (assert' (lib.hasInfix "NUCLEUS_NONINTERACTIVE=1" nixosPlatform) "NixOS platform units lack strict env")
    (assert' (lib.hasInfix "NUCLEUS_NONINTERACTIVE = \"1\"" macosHostAi) "macOS litellm unit lacks strict env")
    (assert' (lib.hasInfix "NUCLEUS_NONINTERACTIVE = \"1\"" macosHostCamilladsp) "macOS camilladsp units lack strict env")
    (assert' (lib.hasInfix "NUCLEUS_NONINTERACTIVE = \"1\"" nixosHostAi) "NixOS litellm unit lacks strict env")
    (assert' (lib.hasInfix "NUCLEUS_NONINTERACTIVE = \"1\"" nixosHostCamilladsp) "NixOS camilladsp units lack strict env")
    (assert' (
      lib.hasInfix "NUCLEUS_NONINTERACTIVE = \"1\"" cloudDrives
      && lib.hasInfix "NUCLEUS_NONINTERACTIVE=1" cloudDrives
    ) "cloud drive units lack strict env")
    (assert' (builtins.all (source: !(lib.hasInfix "/usr/bin/env" source)) [
      posix
      launchd
      macosWatchdog
      macosActivation
      macosHostAi
      macosHostCamilladsp
      nixosPlatform
      nixosHostAi
      nixosHostCamilladsp
      cloudDrives
    ]) "scheduled/service unit sources must not hardcode /usr/bin/env")
  ];
in
builtins.seq (builtins.deepSeq tests null) {
  success = true;
  testCount = builtins.length tests;
  message = "scheduled strict env tests passed";
}
