# tests/src/nucleus_utils/hermes-user-config-tests.nix: pinned declarations for the
# Hermes CLI and gateway profiles in the user-scope module.
#
# Run with: nix-instantiate --eval --strict tests/src/nucleus_utils/hermes-user-config-tests.nix

let
  inherit (import ../../lib.nix) all assert';
  moduleText = builtins.readFile ../../../src/nucleus_utils/hermes-agent.nix;

  # A small substring check keeps this suite pure: no nixpkgs import and no
  # regex escaping of the Nix expressions the module must declare. Builtins do
  # the iteration: a Nix-level recursion here overflows max-call-depth on the
  # full module text.
  contains =
    needle: haystack:
    let
      n = builtins.stringLength needle;
      h = builtins.stringLength haystack;
      starts = builtins.genList (i: i) (if n > h then 0 else h - n + 1);
    in
    builtins.any (i: builtins.substring i n haystack == needle) starts;

  declarations = [
    "services.hermes-agent.settings.terminal.backend = \"local\""
    "services.hermes-agent.settings.approvals.mode = \"smart\""
    "services.hermes-agent.gateway.enable =\n    hostName == \"MacBook\" || hostName == \"NixOS\" || hostName == \"Windows\""
  ];

  tests = builtins.filter (x: x != null) (
    map (
      declaration:
      assert' (contains declaration moduleText) "hermes-agent.nix must declare: ${declaration}"
    ) declarations
  );
in
{
  inherit tests;
  success = all (test: test == null) tests;
  message = "Hermes user config declarations are present";
}
