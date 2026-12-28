# tests/src/nucleus_svc/service-activation-tests.nix: the shared HM service
# health reset hook belongs to service-activation.nix and is imported by home.nix.
#
# Run with:
#   nix-instantiate --eval --strict tests/src/nucleus_svc/service-activation-tests.nix
let
  inherit (import ../../lib.nix) assert';

  lib = import <nixpkgs/lib>;

  stubLib = lib // {
    hm = {
      dag = {
        entryBetween = before: after: body: {
          inherit
            before
            after
            body
            ;
        };
      };
    };
  };

  nucleusPath = "/nix/store/nucleus";

  evaluated = import ../../../src/nucleus_svc/service-activation.nix {
    lib = stubLib;
    nucleusApps = {
      nucleus = nucleusPath;
    };
  };

  activation = evaluated.home.activation.resetServiceHealth;
  body = activation.body;
  parts = lib.splitString "svc reset-health --user" body;
  homeText = builtins.readFile ../../../src/nucleus/home.nix;

  tests = [
    (assert' (
      activation.before == [ "setupLaunchAgents" ]
    ) "resetServiceHealth must run before setupLaunchAgents")
    (assert' (
      activation.after == [ "linkGeneration" ]
    ) "resetServiceHealth must run before linkGeneration")
    (assert' (
      builtins.length parts == 2
    ) "Home Manager activation must call svc reset-health --user exactly once")
    (assert' (
      !(lib.hasInfix "reset-health --system" body)
    ) "Home Manager activation must not reset the SYSTEM health store")
    (assert' (lib.hasInfix "\"${nucleusPath}/bin/nucleus\" svc reset-health --user" body) "Home Manager activation must call the built nucleus command")
    (assert' (lib.hasInfix "NUCLEUS_NONINTERACTIVE=1 \"${nucleusPath}/bin/nucleus\" svc reset-health --user" body) "Home Manager activation must mark the reset noninteractive")
    (assert' (lib.hasInfix "../nucleus_svc/service-activation.nix" homeText) "src/nucleus/home.nix must import ../nucleus_svc/service-activation.nix")
  ];
in
builtins.seq (builtins.deepSeq tests null) {
  success = true;
  testCount = builtins.length tests;
  message = "service activation tests passed";
}
