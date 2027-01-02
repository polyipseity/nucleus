# tests/src/nucleus_gc/gc-activations-tests.nix: shared scheduled GC commands
# carry plain nucleus executables and explicit ownership flags; units own the
# strict environment marker.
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
    gcWeekly = "${nucleusPath}/bin/nucleus gc --no-system-gc --no-nix-gc --no-log-gc --no-sccache-gc";
    logGcSystem = "${nucleusPath}/bin/nucleus logs gc --scope system";
    logGcUser = "${nucleusPath}/bin/nucleus logs gc --scope user";
    nixStoreGc = "${nucleusPath}/bin/nucleus gc nix-store";
  };
  expectedWeeklyFlags = [
    "--no-system-gc"
    "--no-nix-gc"
    "--no-log-gc"
    "--no-sccache-gc"
  ];
  words = command: lib.splitString " " command;
  flagsOf = command: builtins.filter (word: lib.hasPrefix "--" word) (words command);
  gcPipelineCommands = builtins.filter (
    command:
    lib.hasPrefix "${nucleusPath}/bin/nucleus gc" command
    && !(builtins.elem "nix-store" (words command))
    && !(builtins.elem "sccache" (words command))
  ) (builtins.attrValues activations);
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
      (assert' (lib.hasSuffix " gc nix-store" activations.nixStoreGc) "nixStoreGc must own system generations and store collection")
      (assert' (
        builtins.sort builtins.lessThan (flagsOf activations.gcWeekly)
        == builtins.sort builtins.lessThan expectedWeeklyFlags
      ) "gcWeekly must disable every step owned by the other scheduled jobs")
      (assert' (builtins.all (
        command: builtins.elem "--no-nix-gc" (flagsOf command)
      ) gcPipelineCommands) "no scheduled gc pipeline may collect the store a second time")
    ];
in
builtins.seq (builtins.deepSeq tests null) {
  success = true;
  testCount = builtins.length tests;
  message = "GC activation tests passed";
}
