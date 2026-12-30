# tests/src/nucleus_utils/agents-activation-host-gating-tests.nix: the rv package
# step must not run on POSIX hosts.
#
# macOS activation aborted inside `provisionRvPackages`: the entry ran an `rv
# sync` against CRAN on every host, while POSIX R and its whole library set come
# from the Nix R wrapper (src/nucleus_packages/r.nix). Nothing on any POSIX host
# reads the library directory rv writes, so the only POSIX effects were network
# traffic, an unused directory, and a failure mode.
#
# The regression is exactly one deleted `lib.mkIf`, which nix flake check cannot
# see: an ungated activation entry is perfectly valid. This test evaluates the
# real module through the module system for each host platform, so the guard is
# proved by what the module system resolves rather than by matching its text.
#
# Run with: nix-instantiate --eval --strict tests/src/nucleus_utils/agents-activation-host-gating-tests.nix

let
  inherit (import ../../lib.nix) assert';

  lib = import <nixpkgs/lib>;

  # One real package set, pinned to an explicit system so the test does not
  # change meaning with the runner's host; only stdenv.hostPlatform is swapped
  # per target, because that predicate is the whole input the host gate reads.
  basePkgs = import <nixpkgs> { system = "aarch64-darwin"; };

  pkgsFor =
    system:
    basePkgs
    // {
      stdenv = basePkgs.stdenv // {
        hostPlatform = lib.systems.elaborate system;
      };
    };

  # Home Manager's DAG helpers recorded as plain values, so an entry's body and
  # position are inspectable. agents.nix is the module under test and needs no
  # other lib.hm surface.
  hmLib = lib // {
    hm.dag = {
      entryAfter = after: text: {
        inherit after text;
        before = [ ];
      };
      entryBefore = before: text: {
        inherit before text;
        after = [ ];
      };
      entryBetween = before: after: text: { inherit before after text; };
    };
  };

  # The option surface agents.nix assigns into. Only home.activation matters to
  # the assertions; the rest exists so the module evaluates.
  stubOptions = {
    options.home.activation = lib.mkOption {
      type = lib.types.attrsOf lib.types.anything;
      default = { };
    };
    options.home.file = lib.mkOption {
      type = lib.types.attrsOf lib.types.anything;
      default = { };
    };
    options.home.username = lib.mkOption {
      type = lib.types.str;
      default = "testuser";
    };
    options.home.homeDirectory = lib.mkOption {
      type = lib.types.str;
      default = "/Users/testuser";
    };
    options.lib.file.mkOutOfStoreSymlink = lib.mkOption {
      type = lib.types.raw;
      default = source: { inherit source; };
    };
  };

  # Platform and host name paired as the registry pairs them: the gate must key
  # off the platform, so both POSIX hosts are evaluated by their real names.
  evaluatedFor =
    system: hostName:
    lib.evalModules {
      specialArgs = {
        inherit hostName;
        lib = hmLib;
        nucleusApps.nucleus = "/nix/store/nucleus-stub";
        pkgs = pkgsFor system;
        repoRoot = "/repo";
      };
      modules = [
        ../../../src/nucleus_utils/agents.nix
        stubOptions
      ];
    };

  activationFor = system: hostName: (evaluatedFor system hostName).config.home.activation;

  macosActivation = activationFor "aarch64-darwin" "MacBook";
  nixosActivation = activationFor "x86_64-linux" "NixOS";
  windowsActivation = activationFor "x86_64-w64-mingw32" "Windows";

  test_windows_provisions_rv = assert' (
    windowsActivation ? provisionRvPackages
  ) "Windows has no Nix R wrapper, so the rv package step must still run there";

  test_macos_does_not_provision_rv =
    assert' (!(macosActivation ? provisionRvPackages))
      "macOS R libraries come from the Nix R wrapper and nothing reads RV_LIBRARY_DIR, so the rv sync must not run on macOS — it only adds a network failure mode";

  test_nixos_does_not_provision_rv =
    assert' (!(nixosActivation ? provisionRvPackages))
      "NixOS R libraries come from the Nix R wrapper and nothing reads RV_LIBRARY_DIR, so the rv sync must not run on NixOS — it only adds a network failure mode";

  # A gate that also removed the Windows work would satisfy the two assertions
  # above while silently dropping the only host that needs the step.
  test_windows_step_still_runs_the_sync = assert' (lib.hasInfix "packages sync-rv" windowsActivation.provisionRvPackages.text) "the Windows rv entry must still call `nucleus packages sync-rv`";

  test_windows_step_keeps_its_dag_position = assert' (
    windowsActivation.provisionRvPackages.after == [ "provisionHarnessModels" ]
  ) "the Windows rv entry must stay after provisionHarnessModels";

  allTests = [
    test_windows_provisions_rv
    test_macos_does_not_provision_rv
    test_nixos_does_not_provision_rv
    test_windows_step_still_runs_the_sync
    test_windows_step_keeps_its_dag_position
  ];
in
builtins.seq (builtins.deepSeq allTests null) {
  success = true;
  testCount = builtins.length allTests;
  message = "All ${toString (builtins.length allTests)} agents.nix host-gating tests passed";
}
