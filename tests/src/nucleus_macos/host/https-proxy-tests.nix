# tests/src/nucleus_macos/host/https-proxy-tests.nix: the HTTPS proxy launchd
# job carries the PATH its own command line needs.
#
# Run with:
#   nix-instantiate --eval --strict tests/src/nucleus_macos/host/https-proxy-tests.nix
let
  inherit (import ../../../lib.nix) assert';

  lib = import <nixpkgs/lib>;
  evaluated = import ../../../../src/nucleus_macos/host/https-proxy.nix {
    inherit lib;
    config = {
      nucleus.httpsProxy = {
        virtualHosts = { };
      };
      nucleus.logging.systemLogDir = "/Library/Application Support/nucleus/logs";
    };
    pkgs = {
      inherit lib;
      writeText = name: _text: "/nix/store/${name}";
    };
    nucleusApps.nucleus = "/nix/store/nucleus";
    username = "polyipseity";
  };
  environment = evaluated.launchd.daemons.httpsProxy.serviceConfig.EnvironmentVariables;

  tests = [
    (assert' (environment ? PATH) "the proxy job must carry a PATH")
    (assert' (lib.hasInfix "/etc/profiles/per-user/polyipseity/bin" environment.PATH) "the proxy job PATH must include the managed profile directory")
  ];
in
builtins.seq (builtins.deepSeq tests null) {
  success = true;
  testCount = builtins.length tests;
  message = "macOS HTTPS proxy tests passed";
}
