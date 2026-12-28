# tests/src/nucleus_gc/gc-activations-tests.nix: shared scheduled GC commands
# carry plain nucleus executables; units own the strict environment marker.
#
# Run with:
#   nix-instantiate --eval --strict tests/src/nucleus_gc/gc-activations-tests.nix
let
  inherit (import ../../lib.nix) assert';

  lib = import <nixpkgs/lib>;
  nucleusPath = "/nix/store/nucleus";
  activations = import ../../../src/nucleus_gc/gc-activations.nix {
    nucleusApps.nucleus = nucleusPath;
  };
  expected = {
    gcWeekly = "${nucleusPath}/bin/nucleus gc";
    logGcSystem = "${nucleusPath}/bin/nucleus logs gc --scope system";
    logGcUser = "${nucleusPath}/bin/nucleus logs gc --scope user";
    nixStoreGc = "${nucleusPath}/bin/nucleus gc nix-store";
  };
  names = builtins.attrNames activations;
  tests =
    map (
      name:
      assert' (
        activations.${name} == expected.${name}
        && !(lib.hasInfix "/usr/bin/env" activations.${name})
        && !(lib.hasInfix "NUCLEUS_NONINTERACTIVE" activations.${name})
      ) "GC activation must be a plain nucleus command: ${name}"
    ) names
    ++ [
      (assert' (
        builtins.sort builtins.lessThan names == builtins.attrNames expected
      ) "GC activation names must match the expected set")
    ];
in
builtins.seq (builtins.deepSeq tests null) {
  success = true;
  testCount = builtins.length tests;
  message = "GC activation tests passed";
}
