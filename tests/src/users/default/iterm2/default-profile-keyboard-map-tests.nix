# tests/src/users/default/iterm2/default-profile-keyboard-map-tests.nix: managed
# iTerm2 dynamic profile keyboard map tuples and deterministic JSON encoding.
#
# Run with:
#   nix-instantiate --eval --strict tests/src/users/default/iterm2/default-profile-keyboard-map-tests.nix
let
  inherit (import ../../../../lib.nix) assert' all;

  path = ../../../../../src/users/default/iterm2/DynamicProfiles/default-profile.json;
  raw = builtins.readFile path;
  doc = builtins.fromJSON raw;
  profile = builtins.head doc.Profiles;
  keyboardMap = profile."Keyboard Map";

  # Hand-derived from upstream plists/PresetKeyMappings.plist "Natural Text
  # Editing": Option+Left/Right send ESC b / ESC f, Option+Delete sends ESC DEL.
  expected = [
    {
      action = 11;
      key = "0x7f-0x80000";
      text = "0x1b 0x7f";
    }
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
  ];

  tupleTest = e: {
    name = "Keyboard Map ${e.key} = Action ${toString e.action} Text \"${e.text}\"";
    value =
      let
        actual = keyboardMap.${e.key} or null;
      in
      assert' (
        actual != null && actual.Action == e.action && actual.Text == e.text
      ) "expected Action ${toString e.action} Text \"${e.text}\" for ${e.key}";
  };
  tupleTests = builtins.listToAttrs (map tupleTest expected);

  expectedKeys = map (e: e.key) expected;
  exactKeySet =
    builtins.length (builtins.attrNames keyboardMap) == builtins.length expectedKeys
    && all (k: builtins.elem k expectedKeys) (builtins.attrNames keyboardMap);
  exactEntryShape = all (
    k:
    builtins.attrNames keyboardMap.${k} == [
      "Action"
      "Text"
    ]
  ) (builtins.attrNames keyboardMap);

  # builtins.split interleaves separator lists; match only the string lines.
  lines = builtins.filter builtins.isString (builtins.split "\n" raw);
  keysAtIndent =
    indent:
    let
      prefix = builtins.concatStringsSep "" (builtins.genList (_: " ") indent);
      pattern = "^" + prefix + "\"([^\"]+)\":.*";
      matched = builtins.filter (l: builtins.match pattern l != null) lines;
    in
    map (l: builtins.head (builtins.match pattern l)) matched;
  isSorted = xs: xs == builtins.sort (a: b: a < b) xs;
  sortedAtIndents = all (indent: isSorted (keysAtIndent indent)) [
    2
    6
    8
  ];
  singleTrailingNewline = builtins.match ".*\n" raw != null && builtins.match ".*\n\n" raw == null;
  profileIdentity =
    profile.Name == "Default"
    && profile.Guid == "9B6E253F-0528-4F8A-A025-4FD279C73DB1"
    && profile."Option Key Sends" == 2;

  tests = tupleTests // {
    "Keyboard Map has no extra or missing keys" =
      assert' exactKeySet "expected exactly: ${builtins.concatStringsSep ", " expectedKeys}";
    "Keyboard Map entries carry only Action and Text" =
      assert' exactEntryShape "unexpected fields on: ${builtins.concatStringsSep ", " (builtins.attrNames keyboardMap)}";
    "Profile JSON keys are sorted at every object level" =
      assert' sortedAtIndents "unsorted keys at indent 2: ${builtins.concatStringsSep ", " (keysAtIndent 2)}; indent 6: ${builtins.concatStringsSep ", " (keysAtIndent 6)}; indent 8: ${builtins.concatStringsSep ", " (keysAtIndent 8)}";
    "Profile JSON has one trailing newline" = assert' singleTrailingNewline "trailing newline drift";
    "Managed profile identity is unchanged" =
      assert' profileIdentity "profile name, Guid, or Option Key Sends drifted";
  };
in
builtins.seq (builtins.deepSeq tests null) {
  inherit tests;
  success = all (t: t == null) (builtins.attrValues tests);
}
