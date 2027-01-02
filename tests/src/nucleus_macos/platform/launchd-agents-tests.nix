# tests/src/nucleus_macos/platform/launchd-agents-tests.nix: macOS launchd
# agents keep the daily log rotation schedule and never duplicate the root GC
# sweep.
#
# Run with:
#   nix-instantiate --eval --strict tests/src/nucleus_macos/platform/launchd-agents-tests.nix
let
  inherit (import ../../../lib.nix) assert';

  lib = import <nixpkgs/lib>;

  fakePkg = "/nix/store/fake";
  nucleusPath = "/nix/store/nucleus";
  nucleusApps = {
    nucleus = nucleusPath;
  };

  pkgs = {
    inherit lib;
    apple-sdk_27 = fakePkg;
    bash = fakePkg;
    bison = fakePkg;
    bun = fakePkg;
    cacert = fakePkg;
    coreutils = fakePkg;
    findutils = fakePkg;
    flex = fakePkg;
    gcc = fakePkg;
    git = fakePkg;
    global = fakePkg;
    gnumake = fakePkg;
    gperf = fakePkg;
    indent = fakePkg;
    jq = fakePkg;
    libiconv = fakePkg;
    libtool = fakePkg;
    lld = fakePkg;
    llvmPackages = {
      clang = fakePkg;
      clang-tools = fakePkg;
      lld = fakePkg;
      lldb = fakePkg;
    };
    m4 = fakePkg;
    nix = fakePkg;
    ollama = fakePkg;
    ollama-cuda = fakePkg;
    playwright-driver = {
      browsers = fakePkg;
    };
    prek = fakePkg;
    python3 = fakePkg;
    runCommand =
      name: _env: _script:
      "/nix/store/${name}";
    sccache = fakePkg;
    sourcekit-lsp = fakePkg;
    symlinkJoin = _args: "/nix/store/symlink-join";
    unifdef = fakePkg;
    uv = fakePkg;
    writeText = name: _text: "/nix/store/${name}";
    writeTextFile = args: "/nix/store/${args.name}";
  };

  secrets = builtins.fromJSON (
    builtins.readFile ../../../../src/nucleus/environment/env-secrets.json
  );
  sopsSecrets = builtins.listToAttrs (
    map (secret: {
      name = secret.name;
      value = {
        path = "/run/secrets/${secret.name}";
      };
    }) secrets.secrets
  );

  config = {
    home = {
      username = "testuser";
      homeDirectory = "/Users/testuser";
      profileDirectory = "/Users/testuser/.nix-profile";
    };
    modules.gc = {
      expiry = "14d";
      nixStoreExpiry = "14d";
      generationsKeep = 3;
      systemGenerationsKeep = 3;
    };
    nucleus.logging = {
      logDir = "/Users/testuser/Library/Application Support/nucleus/logs";
      rotation.expiry = "14d";
      systemLogDir = "/Library/Application Support/nucleus/logs";
    };
    users.users.testuser = {
      home = "/Users/testuser";
    };
    sops.secrets = sopsSecrets;
  };

  launchdAgents = import ../../../../src/nucleus_macos/platform/launchd-agents.nix {
    inherit
      config
      lib
      pkgs
      nucleusApps
      ;
    username = "testuser";
    hostName = "MacBook";
  };
  gcCommands = import ../../../../src/nucleus_gc/gc-activations.nix { inherit nucleusApps; };

  agents = launchdAgents.launchd.agents;
  agentNames = builtins.attrNames agents;
  logGcUser = agents."log-gc-user".config;
  pipelineCommands =
    builtins.filter
      (
        command:
        lib.hasPrefix "exec ${nucleusPath}/bin/nucleus gc" command
        && !(lib.hasInfix " gc sccache" command)
        && !(lib.hasInfix " gc ds-store" command)
      )
      (
        builtins.concatMap (
          name: builtins.filter (arg: builtins.isString arg) agents.${name}.config.ProgramArguments
        ) agentNames
      );

  tests = [
    (assert' (
      !(builtins.elem "gc-weekly" agentNames)
    ) "macOS user agents must not duplicate the root weekly GC sweep")
    (assert' (
      logGcUser.Label == "local.log-gc-user"
      && logGcUser.StartInterval == 24 * 60 * 60
      && builtins.elem "exec ${gcCommands.logGcUser}" logGcUser.ProgramArguments
    ) "macOS log-gc-user must keep its daily log rotation schedule")
    (assert' (pipelineCommands == [ ]) "macOS user agents must not run the full gc pipeline")
  ];
in
builtins.seq (builtins.deepSeq tests null) {
  success = true;
  testCount = builtins.length tests;
  message = "macOS launchd agent tests passed";
}
