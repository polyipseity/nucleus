# tests/src/nucleus_ai/qmd-tests.nix: qmd GGUF pins, deployment wiring, and durable index.
#
# Verifies:
#   - the lockfile qmd section pins the three GGUFs with revision URLs and SRI hashes
#   - the schema declares qmd as a property and a required root field
#   - the Home Manager module and activation copy script exist and are wired
#   - the qmd option defaults to true and fetchurl is used for each pin
#   - POSIX activation and the Windows sync module create the model, config,
#     and state roots; the Windows apply wires the module with an enable toggle
#   - qmd model, config, and index environment variables reach all hosts
#   - the schema requires a 40-character resolve revision in every qmd URL
#   - the step 12 curl-provisioning pattern is present in the POSIX activation
#     and the Windows apply
#
# Run with:
#   NIX_PATH="nixpkgs=/nix/store/pnb7zm1bb7a7i5005i7h5r1gh45p554i-source" \
#     nix-instantiate --eval --strict tests/src/nucleus_ai/qmd-tests.nix

let
  inherit (import ../../lib.nix) assert';

  lib = import <nixpkgs/lib>;

  repoRoot = ../../..;
  readRepo = path: builtins.readFile (repoRoot + "/${path}");
  hasPath = path: builtins.pathExists (repoRoot + "/${path}");

  lockfile = builtins.fromJSON (readRepo "src/lockfiles/lockfile.json");
  schema = builtins.fromJSON (readRepo "src/lockfiles/lockfile.schema.json");
  srt = builtins.fromJSON (readRepo "src/users/default/srt/settings.json");

  qmdPins = lockfile.qmd or { };
  expectedPins = {
    "embeddinggemma-300M-Q8_0.gguf" = {
      revision = "0f741b5a6585bd53aeb15cd1372c56f2a0f65e12";
      hash = "sha256-tc6dd6P8Szs5zLVkPDZ3eRHMTrRqZpYurfo/X2BJDWM=";
    };
    "qmd-query-expansion-1.7B-q4_k_m.gguf" = {
      revision = "7816de0b72572c6c860ca1eddf97ba9e7fb8cc65";
      hash = "sha256-AA37HAbvpqBJ6fZLqSHDdA4kVPYqurb6EOd70wuyvMA=";
    };
    "qwen3-reranker-0.6b-q8_0.gguf" = {
      revision = "a02f48bb4f057028298c21fa033da2b30d7742d5";
      hash = "sha256-IsmXnOT7zcWs3DEMZkHDJ5fv8aqYC496Lbio6iNCmkg=";
    };
  };

  pinIsWellFormed =
    name:
    let
      pin = qmdPins.${name} or { };
      expected = expectedPins.${name};
      url = pin.url or "";
    in
    lib.isAttrs pin
    && pin.revision or "" == expected.revision
    && pin.hash or "" == expected.hash
    && lib.hasPrefix "https://huggingface.co/" url
    && lib.hasInfix "/resolve/${expected.revision}/" url
    && lib.hasInfix name url;

  schemaHasProperty = lib.hasAttrByPath [ "properties" "qmd" ] schema;
  schemaRequiresSection = lib.elem "qmd" (schema.required or [ ]);
  schemaUrlPattern = schema.properties.qmd.additionalProperties.properties.url.pattern or "";
  schemaPinsResolveRevision =
    lib.hasPrefix "^https://" schemaUrlPattern
    && lib.hasInfix "/resolve/[0-9a-f]{40}/" schemaUrlPattern;

  modulePath = "src/nucleus_ai/qmd.nix";
  moduleText = if hasPath modulePath then readRepo modulePath else "";
  homeNixText = readRepo "src/nucleus/home.nix";
  scriptPath = "src/nucleus_utils/artifacts.py";

  optionDefaultsTrue = lib.hasInfix "default = true;" moduleText;
  fetchurlWired = lib.hasInfix "pkgs.fetchurl" moduleText;
  activationWired = lib.hasInfix "fetchQmdModels" moduleText;
  modelsTargetWired = lib.hasInfix "models/qmd" moduleText;
  posixCreatesParents =
    lib.hasInfix "mkdir" moduleText
    && lib.hasInfix "config/qmd" moduleText
    && lib.hasInfix "state/qmd" moduleText;

  artifactsPath = "src/nucleus_windows/artifacts.py";
  artifactsText = if hasPath artifactsPath then readRepo artifactsPath else "";
  entriesPath = "src/nucleus_windows/service_entries.py";
  entriesText = if hasPath entriesPath then readRepo entriesPath else "";
  applyText = readRepo "src/nucleus_windows/apply.py";
  syncReadsPins = lib.hasInfix "section=\"qmd\"" artifactsText;
  syncCreatesParents =
    lib.hasInfix "config" entriesText
    && lib.hasInfix "state" entriesText
    && lib.hasInfix "qmd" entriesText;
  applyWiresSync =
    lib.hasInfix "\"--section\"" applyText
    && lib.hasInfix "\"qmd\"" applyText
    && lib.hasInfix "options.user_state" applyText;

  envText = readRepo "src/nucleus/config/env-secrets.nix";
  dscText = readRepo "src/nucleus_windows/host/user/env.dsc.yml";
  envVarWired = name: lib.hasInfix "${name} = {" envText && lib.hasInfix "name: ${name}" dscText;

  allowedDomains = srt.network.allowedDomains or [ ];
  srtWired =
    builtins.elem "*.hf.co" allowedDomains && builtins.elem "cas-server.xethub.hf.co" allowedDomains;

  patternText = readRepo "src/nucleus_check/checks/repo_policy_pattern.py";
  curlPatternWired =
    lib.hasInfix "_curl_artifact_provisioning" patternText
    && lib.hasInfix "curl provisioning policy" patternText;

  allTests = [
    (assert' (
      builtins.attrNames qmdPins == builtins.attrNames expectedPins
    ) "the qmd lockfile section must pin exactly the three expected GGUF files")
    (assert' schemaHasProperty "lockfile schema must declare a qmd property")
    (assert' schemaRequiresSection "lockfile schema must require the qmd section")
    (assert' (hasPath modulePath) "src/nucleus_ai/qmd.nix must exist")
    (assert' (lib.hasInfix "../nucleus_ai/qmd.nix" homeNixText) "src/nucleus/home.nix must import ../nucleus_ai/qmd.nix")
    (assert' (hasPath scriptPath) "src/nucleus_utils/artifacts.py must own the model deploy verb")
    (assert' (lib.hasInfix "artifacts deploy-models" moduleText) "the activation must deploy the models through the artifacts verb")
    (assert' (lib.hasInfix "programs.qmd.provisionModels" moduleText) "the module must declare programs.qmd.provisionModels")
    (assert' optionDefaultsTrue "programs.qmd.provisionModels must default to true")
    (assert' fetchurlWired "the qmd pins must be fetched with pkgs.fetchurl")
    (assert' activationWired "the module must wire an activation copy entry")
    (assert' modelsTargetWired "the activation copy must deploy under models/qmd")
    (assert' (envVarWired "QMD_EMBED_MODEL") "QMD_EMBED_MODEL must be catalogued and set on Windows")
    (assert' (envVarWired "QMD_RERANK_MODEL") "QMD_RERANK_MODEL must be catalogued and set on Windows")
    (assert' (envVarWired "QMD_GENERATE_MODEL") "QMD_GENERATE_MODEL must be catalogued and set on Windows")
    (assert' (envVarWired "QMD_CONFIG_DIR") "QMD_CONFIG_DIR must be catalogued and set on Windows")
    (assert' (envVarWired "INDEX_PATH") "INDEX_PATH must be catalogued and set on Windows")
    (assert' (lib.hasInfix "state/qmd/index.sqlite" envText) "the managed index must live at state/qmd/index.sqlite")
    (assert' posixCreatesParents "the POSIX activation must create the managed config and state parents")
    (assert' (hasPath entriesPath) "src/nucleus_windows/service_entries.py must exist")
    (assert' syncReadsPins "the Windows sync module must read the lockfile qmd pins")
    (assert' syncCreatesParents "the Windows sync module must create the model, config, and state roots")
    (assert' applyWiresSync "the Windows apply must call the artifacts step for qmd behind an enable/disable toggle")
    (assert' schemaPinsResolveRevision "the qmd URL schema must require a /resolve/40-hex-revision/ path")
    (assert' srtWired "srt must allow the HuggingFace CDN domains")
    (assert' curlPatternWired "step 12 must reject new curl-based artifact provisioning in both host paths")
  ]
  ++ lib.map (
    name:
    assert' (pinIsWellFormed name) "qmd.$name must pin the API-reported revision, SRI hash, and revision URL"
  ) (builtins.attrNames expectedPins);
in
builtins.seq (builtins.deepSeq allTests null) {
  success = true;
  testCount = builtins.length allTests;
  message = "All ${toString (builtins.length allTests)} qmd provisioning tests passed (${toString (builtins.length (lib.attrNames expectedPins))} hashed model pins)";
}
