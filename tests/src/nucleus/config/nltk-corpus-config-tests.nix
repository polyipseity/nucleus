# tests/src/nucleus/config/nltk-corpus-config-tests.nix: apply-time cmudict pin, managed
# NLTK_DATA resolution, and cross-host wiring.
#
# Asserts that NLTK_DATA is declared in the env catalog from the managed corpus
# directory rather than left to an NLTK default, that both env vars reach every
# host, and that srt can write the corpus directory on each host.
let
  inherit (import ../../../lib.nix) assert';

  repoRoot = ../../../..;
  readRepo = path: builtins.readFile (repoRoot + "/${path}");
  pathExists = path: builtins.pathExists (repoRoot + "/${path}");
  readIfExists = path: if pathExists path then readRepo path else "";

  # Environment variables are evaluated with a minimal lib/pkgs stub: the
  # catalog is pure data and must not need a nixpkgs download in a focused test.
  recursiveUpdate =
    a: b:
    if builtins.isAttrs a && builtins.isAttrs b then
      builtins.listToAttrs (
        map (name: {
          inherit name;
          value =
            if builtins.hasAttr name a && builtins.hasAttr name b then
              recursiveUpdate a.${name} b.${name}
            else if builtins.hasAttr name a then
              a.${name}
            else
              b.${name};
        }) (builtins.attrNames (a // b))
      )
    else
      b;

  libStub = {
    concatStringsSep = sep: list: builtins.concatStringsSep sep list;
    concatMapStringsSep =
      sep: f: list:
      builtins.concatStringsSep sep (map f list);
    filter = builtins.filter;
    filterAttrs =
      pred: attrs:
      builtins.listToAttrs (
        map (name: {
          inherit name;
          value = attrs.${name};
        }) (builtins.filter (name: pred name attrs.${name}) (builtins.attrNames attrs))
      );
    genAttrs =
      names: f:
      builtins.listToAttrs (
        map (name: {
          inherit name;
          value = f name;
        }) names
      );
    hasInfix =
      needle: hay:
      let
        escape =
          builtins.replaceStrings
            [
              "\\"
              "."
              "["
              "]"
              "("
              ")"
              "*"
              "+"
              "?"
              "^"
              "$"
              "|"
            ]
            [
              "\\\\"
              "\\."
              "\\["
              "\\]"
              "\\("
              "\\)"
              "\\*"
              "\\+"
              "\\?"
              "\\^"
              "\\$"
              "\\|"
            ];
      in
      builtins.match ".*${escape needle}.*" hay != null;
    optionalAttrs = cond: attrs: if cond then attrs else { };
    optionalString = cond: str: if cond then str else "";
    recursiveUpdate = recursiveUpdate;
    strings = {
      escapeShellArg = s: "'${builtins.replaceStrings [ "'" ] [ "'\\''" ] s}'";
    };
    unique = list: builtins.foldl' (acc: x: if builtins.elem x acc then acc else acc ++ [ x ]) [ ] list;
  };

  pkgsStub = {
    lib = libStub;
    stdenv.hostPlatform.isDarwin = false;
  };

  mkEnvVars =
    hostName:
    import ../../../../src/nucleus/config/env-secrets.nix {
      pkgs = pkgsStub;
      lib = libStub;
      config = { };
      inherit hostName;
      username = "test";
    };

  envVars = mkEnvVars "NixOS";
  envVarsMac = mkEnvVars "MacBook";

  rootsFor =
    isDarwin:
    import ../../../../src/nucleus/config/nucleus-roots.nix {
      pkgs = {
        stdenv.hostPlatform.isDarwin = isDarwin;
      };
    };

  darwinRoot = (rootsFor true).nucleusUserRootFor "/Users/test";
  nixosRoot = (rootsFor false).nucleusUserRootFor "/home/test";
  corpusRel = "/corpora/nltk";

  pinPath = "src/lockfiles/lockfile.json";
  pin = builtins.fromJSON (readRepo pinPath);
  cmudictPin = pin.nltk.cmudict or { };
  schema = builtins.fromJSON (readRepo "src/lockfiles/lockfile.schema.json");

  srtPath = "src/users/default/srt/settings.json";
  srt = if pathExists srtPath then builtins.fromJSON (readRepo srtPath) else { };
  allowWrite = srt.filesystem.allowWrite or [ ];

  agentsNix = readIfExists "src/nucleus_utils/agents.nix";
  posixScriptPath = "src/nucleus_utils/artifacts.py";
  windowsModulePath = "src/nucleus_windows/artifacts.py";
  windowsModule = readIfExists windowsModulePath;
  applyPy = readIfExists "src/nucleus_windows/apply.py";
  userDsc = readIfExists "src/nucleus_windows/host/user/env.dsc.yml";
  systemDsc = readIfExists "src/nucleus_windows/host/system/env.dsc.yml";

  expectedUrl = "https://raw.githubusercontent.com/nltk/nltk_data/gh-pages/packages/corpora/cmudict.zip";
  expectedHash = "sha256-0HzKR/1yrTLqnYrRIZ+FMB7q9FaPi2tzdHUGpx+1r9Y=";

  nltkDataEntry = envVars.catalog.NLTK_DATA or { };
  macDataEntry = envVarsMac.catalog.NLTK_DATA or { };

  test_pin_url = assert' (
    cmudictPin.url or "" == expectedUrl
  ) "cmudict pin url must match the nltk_data index entry, found: ${cmudictPin.url or "<missing>"}";

  test_pin_hash =
    assert' (cmudictPin.hash or "" == expectedHash)
      "cmudict pin hash must match the nltk_data index entry in SRI form, found: ${cmudictPin.hash or "<missing>"}";

  test_old_pin_removed = assert' (
    !pathExists "src/nucleus_ai/configs/nltk-corpus.json"
    && !pathExists "src/nucleus_ai/configs/nltk-corpus.schema.json"
  ) "the cmudict pin must live only in the lockfile, not in src/nucleus_ai/configs/";

  test_schema_declares_nltk = assert' (
    builtins.hasAttr "nltk" (schema.properties or { })
    && builtins.elem "nltk" (schema.required or [ ])
    && schema.properties.nltk.properties.cmudict.properties.url.const or "" == expectedUrl
    &&
      (schema.properties.nltk.properties.cmudict.properties.hash.pattern or "")
      == "^sha256-[A-Za-z0-9+/]{43}=$"
  ) "the lockfile schema must require nltk.cmudict with the exact URL and an SRI hash";

  test_nltk_data_is_user_specific = assert' (
    nltkDataEntry ? userSpecific && nltkDataEntry.userSpecific == true
  ) "NLTK_DATA must be user-specific because the corpus lives under the per-user nucleus root";

  test_nltk_data_has_no_default = assert' (
    !(nltkDataEntry.values or { } ? default)
  ) "NLTK_DATA must resolve from explicit per-host values, never a runtime default";

  test_nltk_data_macos = assert' (
    (macDataEntry.values or { }).MacBook or "" == "${darwinRoot}${corpusRel}"
  ) "NLTK_DATA on macOS must point at the managed corpus directory under the USER root";

  test_nltk_data_nixos = assert' (
    (nltkDataEntry.values or { }).NixOS or "" == "${nixosRoot}${corpusRel}"
  ) "NLTK_DATA on NixOS must point at the managed corpus directory under the USER root";

  test_nltk_data_windows = assert' (
    (nltkDataEntry.values or { }).Windows or "" == "%LOCALAPPDATA%\\nucleus\\corpora\\nltk"
  ) "NLTK_DATA on Windows must point at the managed corpus directory under the USER root";

  test_nltk_data_resolved = assert' (
    envVars.resolveValue "NLTK_DATA" "NixOS" == "${nixosRoot}${corpusRel}"
  ) "the catalog resolver must return the managed NLTK_DATA path";

  test_proxied_urlopen_all_hosts = assert' (builtins.all
    (host: envVars.resolveValue "NLTK_ALLOW_PROXIED_URLOPEN" host == "1")
    [
      "MacBook"
      "NixOS"
      "Windows"
    ]
  ) "NLTK_ALLOW_PROXIED_URLOPEN must be 1 on every host";

  test_srt_grants_corpus_directory = assert' (builtins.all (entry: builtins.elem entry allowWrite) [
    "~/Library/Application Support/nucleus/corpora/nltk"
    "~/.local/share/nucleus/corpora/nltk"
    "~/AppData/Local/nucleus/corpora/nltk"
  ]) "srt filesystem.allowWrite must grant the corpus directory on every host";

  test_posix_script_present = assert' (pathExists posixScriptPath) "${posixScriptPath} must own the corpus unpack verb for POSIX apply-time provisioning";

  test_posix_activation_wired = assert' (
    libStub.hasInfix "provisionNltkCorpus" agentsNix
    && libStub.hasInfix "artifacts unpack-corpus" agentsNix
    && libStub.hasInfix "nltkCorpusArchive" agentsNix
  ) "agents.nix must pass the fetched cmudict store path to the corpus unpack verb";

  test_posix_fetchurl_wired = assert' (
    libStub.hasInfix "lockfile.nltk.cmudict" agentsNix
    && libStub.hasInfix "pkgs.fetchurl" agentsNix
    && libStub.hasInfix "cmudict.zip" agentsNix
  ) "the POSIX provision must fetch the lockfile pin with pkgs.fetchurl";

  test_windows_module_present = assert' (pathExists windowsModulePath) "${windowsModulePath} must exist for Windows apply-time provisioning";

  test_windows_module_reads_shared_pin = assert' (libStub.hasInfix "section=\"nltk\"" windowsModule) "the Windows provisioning step must declare the same lockfile section as POSIX";

  test_windows_apply_wired = assert' (
    libStub.hasInfix "\"--section\"" applyPy
    && libStub.hasInfix "\"nltk\"" applyPy
    && libStub.hasInfix "options.user_state" applyPy
  ) "the Windows apply must call the artifacts step for nltk behind an enable/disable toggle";

  test_windows_dsc_wired = assert' (
    libStub.hasInfix "name: NLTK_DATA" userDsc
    && libStub.hasInfix "name: NLTK_ALLOW_PROXIED_URLOPEN" systemDsc
  ) "Windows DSC must set NLTK_DATA at User scope and NLTK_ALLOW_PROXIED_URLOPEN at Machine scope";

  allTests = [
    test_pin_url
    test_pin_hash
    test_old_pin_removed
    test_schema_declares_nltk
    test_nltk_data_is_user_specific
    test_nltk_data_has_no_default
    test_nltk_data_macos
    test_nltk_data_nixos
    test_nltk_data_windows
    test_nltk_data_resolved
    test_proxied_urlopen_all_hosts
    test_srt_grants_corpus_directory
    test_posix_script_present
    test_posix_activation_wired
    test_posix_fetchurl_wired
    test_windows_module_present
    test_windows_module_reads_shared_pin
    test_windows_apply_wired
    test_windows_dsc_wired
  ];
in
builtins.seq (builtins.deepSeq allTests null) {
  success = true;
  testCount = builtins.length allTests;
  message = "All ${toString (builtins.length allTests)} nltk corpus config tests passed";
}
