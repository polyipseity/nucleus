# tests/src/nucleus_macos/host/iterm2-global-key-map-tests.nix: exact iTerm2 global key
# binding tuples in the MacBook defaults domain.
#
# Run with:
#   nix-instantiate --eval --strict tests/src/nucleus_macos/host/iterm2-global-key-map-tests.nix
let
  inherit (import ../../../lib.nix) assert' all;

  # defaults.nix uses lib.toLower only for already-lowercase overlay names.
  stubLib = {
    toLower = s: s;
  };
  module = import ../../../../src/nucleus_macos/host/defaults.nix {
    lib = stubLib;
    repoRoot = builtins.toString ../../../..;
    username = "test-user";
  };
  global = module.system.defaults.CustomUserPreferences."com.googlecode.iterm2".GlobalKeyMap;

  # Hand-copied from upstream plists/DefaultGlobalKeyMap.plist (iTerm2 3.7.3).
  # A user GlobalKeyMap replaces the shipped map wholesale, so every one of
  # these tuples must also be present unless deliberately overridden below.
  shipped = [
    {
      action = 39;
      key = "0x19-0x60000";
      text = "";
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
    {
      action = 7;
      key = "0xf700-0x300000";
      text = "";
    }
    {
      action = 6;
      key = "0xf701-0x300000";
      text = "";
    }
    {
      action = 2;
      key = "0xf702-0x300000";
      text = "";
    }
    {
      action = 0;
      key = "0xf703-0x300000";
      text = "";
    }
    {
      action = 5;
      key = "0xf729-0x100000";
      text = "";
    }
    {
      action = 4;
      key = "0xf72b-0x100000";
      text = "";
    }
    {
      action = 9;
      key = "0xf72c-0x100000";
      text = "";
    }
    {
      action = 9;
      key = "0xf72c-0x20000";
      text = "";
    }
    {
      action = 8;
      key = "0xf72d-0x100000";
      text = "";
    }
    {
      action = 8;
      key = "0xf72d-0x20000";
      text = "";
    }
    {
      action = 32;
      key = "0x9-0x40000";
      text = "";
    }
  ];

  # The four deliberate global deviations from the shipped map.
  changed = [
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
  ];
  overrides = builtins.listToAttrs (
    map (e: {
      name = e.key;
      value = e;
    }) changed
  );
  shippedKeys = map (e: e.key) shipped;
  expected =
    map (e: overrides.${e.key} or e) shipped
    ++ builtins.filter (e: !builtins.elem e.key shippedKeys) changed;

  tupleTest = e: {
    name = "GlobalKeyMap ${e.key} = Action ${toString e.action} Text \"${e.text}\"";
    value =
      let
        actual = global.${e.key} or null;
      in
      assert' (
        actual != null && actual.Action == e.action && actual.Text == e.text
      ) "expected Action ${toString e.action} Text \"${e.text}\" for ${e.key}";
  };
  tupleTests = builtins.listToAttrs (map tupleTest expected);

  expectedKeys = map (e: e.key) expected;
  exactKeySet =
    builtins.length (builtins.attrNames global) == builtins.length expectedKeys
    && all (k: builtins.elem k expectedKeys) (builtins.attrNames global);
  exactEntryShape = all (
    k:
    builtins.attrNames global.${k} == [
      "Action"
      "Text"
    ]
  ) (builtins.attrNames global);

  tests = tupleTests // {
    "GlobalKeyMap has no extra or missing keys" =
      assert' exactKeySet "expected exactly: ${builtins.concatStringsSep ", " expectedKeys}";
    "GlobalKeyMap entries carry only Action and Text" =
      assert' exactEntryShape "unexpected fields on: ${builtins.concatStringsSep ", " (builtins.attrNames global)}";
  };
in
builtins.seq (builtins.deepSeq tests null) {
  inherit tests;
  success = all (t: t == null) (builtins.attrValues tests);
}
