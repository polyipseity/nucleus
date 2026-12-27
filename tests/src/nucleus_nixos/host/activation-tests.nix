# tests/src/nucleus_nixos/host/activation-tests.nix: NixOS system activation
# resets the SYSTEM health store as root after root symlink setup.
#
# Run with:
#   nix-instantiate --eval --strict tests/src/nucleus_nixos/host/activation-tests.nix
let
  inherit (import ../../../lib.nix) assert';

  lib = import <nixpkgs/lib>;
  nucleusPath = "/nix/store/nucleus";
  username = "testuser";

  evaluated = import ../../../../src/nucleus_nixos/host/activation.nix {
    config = {
      nucleus.logging = {
        logDir = "/home/testuser/.local/share/nucleus/logs";
        rotation.expiry = "14d";
        systemLogDir = "/var/lib/nucleus/logs";
      };
      modules.gc = {
        expiry = "14d";
        generationsKeep = 3;
        nixStoreExpiry = "14d";
        systemGenerationsKeep = 3;
      };
      users.users.${username} = {
        home = "/home/testuser";
        group = "users";
      };
      home-manager.users.${username}.home.profileDirectory = "/home/testuser/.nix-profile";
    };
    inherit lib;
    pkgs = {
      writeText = name: _text: "/nix/store/${name}";
    };
    inherit username;
    nucleusApps = {
      nucleus = nucleusPath;
    };
  };

  activationScripts = evaluated.system.activationScripts;
  reset = activationScripts.nixosResetServiceHealth;
  resetBody = reset.content or reset;
  bodyTexts = builtins.map (
    name:
    let
      value = activationScripts.${name};
    in
    if builtins.isAttrs value then value.content or value.text or "" else value
  ) (builtins.attrNames activationScripts);
  allText = builtins.concatStringsSep "\n" bodyTexts;
  systemParts = lib.splitString "svc reset-health --system" allText;

  tests = [
    (assert' (lib.hasInfix "\"${nucleusPath}/bin/nucleus\" svc reset-health --system" resetBody) "NixOS activation must reset the SYSTEM health store")
    (assert' (
      builtins.length systemParts == 2
    ) "NixOS system activation must call svc reset-health --system once")
    (assert' (
      !(lib.hasInfix "reset-health --user" allText)
    ) "NixOS system activation must not reset the USER health store")
    (assert' (
      reset._type or "" == "order" && (reset.priority or 0) == 1500
    ) "nixosResetServiceHealth must use lib.mkAfter")
    (assert' (
      (activationScripts.nixosNucleusRootSymlinks._type or "") == "order"
    ) "NixOS root symlink setup must remain an ordered activation script")
  ];
in
builtins.seq (builtins.deepSeq tests null) {
  success = true;
  testCount = builtins.length tests;
  message = "NixOS activation tests passed";
}
