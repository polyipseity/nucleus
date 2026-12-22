# tests/src/nucleus_ai/deepfilternet-tests.nix: DeepFilterNet3 ONNX model pin and deployment.
#
# Verifies:
#   • the lockfile `deepfilternet` section is non-empty and every entry is a
#     {url, revision, hash} object whose url embeds its own revision
#   • the schema declares deepfilternet as a property and a required root field
#   • POSIX deployment is wired: deepfilternet.nix exists, is imported by
#     home.nix, and the fetch script exists
#   • Windows deployment is wired: the artifacts step deploys it and the apply
#     called from the Windows apply
#
# The installed-version probe that hashes the deployed model is
# `nucleus_update.verify`, and tests/src/nucleus_update/test_verify.py covers it.
#
# Run with:
#   NIX_PATH="nixpkgs=/nix/store/pnb7zm1bb7a7i5005i7h5r1gh45p554i-source" \
#     nix-instantiate --eval --strict tests/src/nucleus_ai/deepfilternet-tests.nix

let
  inherit (import ../../lib.nix) assert';

  lib = import <nixpkgs/lib>;

  repoRoot = ../../..;
  readRepo = path: builtins.readFile (repoRoot + "/${path}");
  hasPath = path: builtins.pathExists (repoRoot + "/${path}");

  lockfile = builtins.fromJSON (readRepo "src/lockfiles/lockfile.json");
  schema = builtins.fromJSON (readRepo "src/lockfiles/lockfile.schema.json");

  deepfilternetPins = lockfile.deepfilternet or { };
  deepfilternetModels = lib.attrNames deepfilternetPins;

  sectionNotEmpty = deepfilternetModels != [ ];

  pinIsWellFormed =
    name:
    let
      pin = deepfilternetPins.${name};
      url = pin.url or "";
      revision = pin.revision or "";
    in
    lib.isAttrs pin
    && lib.hasPrefix "sha256-" (pin.hash or "")
    && lib.hasPrefix "https://" url
    && lib.hasInfix revision url
    && (builtins.stringLength revision) == 40;

  schemaHasProperty = lib.hasAttrByPath [ "properties" "deepfilternet" ] schema;
  schemaRequires = schema.required or [ ];
  schemaRequiresSection = lib.elem "deepfilternet" schemaRequires;

  homeNixText = readRepo "src/nucleus/home.nix";
  homeImportsDeepfilternet = lib.hasInfix "../nucleus_ai/deepfilternet.nix" homeNixText;

  deepfilternetModuleExists = hasPath "src/nucleus_ai/deepfilternet.nix";
  deepfilternetModuleText = readRepo "src/nucleus_ai/deepfilternet.nix";
  deepfilternetDeploysViaUtils = lib.hasInfix "artifacts deploy-models" deepfilternetModuleText;

  syncPs1Exists = hasPath "src/nucleus_windows/artifacts.py";
  applyText = readRepo "src/nucleus_windows/apply.py";
  applyDotSourcesSync =
    lib.hasInfix "\"--section\"" applyText && lib.hasInfix "\"deepfilternet\"" applyText;

  allTests = [
    (assert' sectionNotEmpty "the lockfile must carry a non-empty deepfilternet section")
    (assert' schemaHasProperty "lockfile schema must declare a deepfilternet property")
    (assert' schemaRequiresSection "lockfile schema must require the deepfilternet section")
    (assert' deepfilternetModuleExists "src/nucleus_ai/deepfilternet.nix must exist")
    (assert' homeImportsDeepfilternet "src/nucleus/home.nix must import ../nucleus_ai/deepfilternet.nix")
    (assert' deepfilternetDeploysViaUtils "src/nucleus_ai/deepfilternet.nix must deploy the weights through nucleus utils artifacts deploy-models")
    (assert' syncPs1Exists "src/nucleus_windows/artifacts.py must exist")
    (assert' applyDotSourcesSync "the Windows apply must call the artifacts step for the deepfilternet section")
  ]
  ++ lib.map (
    name:
    assert' (pinIsWellFormed name) "deepfilternet.$name must be a {url, revision, hash} object whose url embeds its 40-character revision"
  ) deepfilternetModels;
in
builtins.seq (builtins.deepSeq allTests null) {
  success = true;
  testCount = builtins.length allTests;
  message = "All ${toString (builtins.length allTests)} DeepFilterNet model tests passed (${toString (builtins.length deepfilternetModels)} hashed model pin(s))";
}
