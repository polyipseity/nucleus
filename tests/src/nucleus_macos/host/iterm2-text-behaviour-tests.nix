# tests/src/nucleus_macos/host/iterm2-text-behaviour-tests.nix: iTerm2 app-level text
# keys, the AIFeature keys that stay out of the managed defaults set, and the
# owner-approved global and profile key bindings.
#
# Run with:
#   nix-instantiate --eval --strict tests/src/nucleus_macos/host/iterm2-text-behaviour-tests.nix
let
  inherit (import ../../../lib.nix) assert' all;

  stubLib = {
    toLower = s: s;
  };
  module = import ../../../../src/nucleus_macos/host/defaults.nix {
    lib = stubLib;
    repoRoot = builtins.toString ../../../..;
    username = "test-user";
  };
  iterm = module.system.defaults.CustomUserPreferences."com.googlecode.iterm2";
  global = iterm.GlobalKeyMap;
  profileDoc = builtins.fromJSON (
    builtins.readFile ../../../../src/users/default/iterm2/DynamicProfiles/default-profile.json
  );
  keyboardMap = (builtins.head profileDoc.Profiles)."Keyboard Map";

  # Four approved global overrides, two preserved shipped tuples, and three
  # profile tuples, all copied verbatim from the approved plan.
  globalBindings = [
    {
      action = 2;
      key = "0xf702-0x340000";
      text = "";
    }
    {
      action = 0;
      key = "0xf703-0x340000";
      text = "";
    }
    {
      action = 11;
      key = "0xf702-0x300000";
      text = "0x1";
    }
    {
      action = 11;
      key = "0xf703-0x300000";
      text = "0x5";
    }
    {
      action = 33;
      key = "0xf702-0x320000";
      text = "";
    }
    {
      action = 34;
      key = "0xf703-0x320000";
      text = "";
    }
  ];
  profileBindings = [
    {
      action = 10;
      key = "f702-0x280000";
      text = "b";
    }
    {
      action = 10;
      key = "f703-0x280000";
      text = "f";
    }
    {
      action = 11;
      key = "0x7f-0x80000";
      text = "0x1b 0x7f";
    }
  ];

  tupleTest =
    mapName: bindings:
    builtins.listToAttrs (
      map (e: {
        name = "${mapName} ${e.key} = Action ${toString e.action} Text \"${e.text}\"";
        value =
          let
            actual = (if mapName == "GlobalKeyMap" then global else keyboardMap).${e.key} or null;
          in
          assert' (
            actual != null && actual.Action == e.action && actual.Text == e.text
          ) "expected Action ${toString e.action} Text \"${e.text}\" for ${e.key}";
      }) bindings
    );
  bindingTests = tupleTest "GlobalKeyMap" globalBindings // tupleTest "Keyboard Map" profileBindings;

  aiFeatureKeys = [
    "AIFeatureFunctionCalling"
    "AIFeatureHostedCodeInterpreter"
    "AIFeatureHostedFileSearch"
    "AIFeatureHostedWebSearch"
    "AIFeatureStreamingResponses"
  ];

  tests =
    bindingTests
    // {
      "SpellChecking is true" = assert' (
        (iterm.SpellChecking or null) == true
      ) "expected SpellChecking = true";
      "AICompletionsEnabled is false" = assert' (
        (iterm.AICompletionsEnabled or null) == false
      ) "expected AICompletionsEnabled = false";
      "no AIFeature keys are managed" = assert' (
        !(builtins.any (k: builtins.match "AIFeature.*" k != null) (builtins.attrNames iterm))
      ) "unexpected AIFeature key in managed defaults";
    }
    // builtins.listToAttrs (
      map (k: {
        name = "${k} is absent";
        value = assert' (!(builtins.hasAttr k iterm)) "${k} must stay unmanaged";
      }) aiFeatureKeys
    );
in
builtins.seq (builtins.deepSeq tests null) {
  inherit tests;
  success = all (t: t == null) (builtins.attrValues tests);
}
