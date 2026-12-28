# tests/src/nucleus_macos/host/activation-tests.nix: macOS system activation
# resets the SYSTEM health store through the built nucleus command.
#
# Run with:
#   nix-instantiate --eval --strict tests/src/nucleus_macos/host/activation-tests.nix
let
  inherit (import ../../../lib.nix) assert';

  lib = import <nixpkgs/lib>;
  fakePkg = "/nix/store/fake";
  stubPkgs = {
    inherit lib;
    apple-sdk_27 = fakePkg;
    bison = fakePkg;
    cacert = fakePkg;
    flex = fakePkg;
    gcc = fakePkg;
    git = fakePkg;
    global = fakePkg;
    gnumake = fakePkg;
    gperf = fakePkg;
    indent = fakePkg;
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
    playwright-driver = {
      browsers = fakePkg;
    };
    python3 = fakePkg;
    runCommand =
      name: _env: _script:
      "/nix/store/${name}";
    sccache = fakePkg;
    sourcekit-lsp = fakePkg;
    symlinkJoin = _args: "/nix/store/apple-sdk-enhanced";
    unifdef = fakePkg;
    writeText = name: _text: "/nix/store/${name}";
    writeTextFile = args: "/nix/store/${args.name}";
  };

  nucleusPath = "/nix/store/nucleus";

  evaluated = import ../../../../src/nucleus_macos/host/activation.nix {
    config.nucleus.logging.systemLogDir = "/Library/Application Support/nucleus/logs";
    inherit lib;
    pkgs = stubPkgs;
    nucleusApps = {
      nucleus = nucleusPath;
    };
  };

  activationScripts = evaluated.system.activationScripts;
  unwrap =
    value:
    if builtins.isAttrs value then
      if value ? content then
        value.content
      else if value ? text then
        unwrap value.text
      else
        ""
    else
      value;
  extra = unwrap activationScripts.extraActivation;
  post = unwrap activationScripts.postActivation;
  bodyTexts = builtins.map (name: unwrap activationScripts.${name}) (
    builtins.attrNames activationScripts
  );
  allText = builtins.concatStringsSep "\n" bodyTexts;
  systemParts = lib.splitString "svc reset-health --system" allText;

  tests = [
    (assert' (lib.hasInfix "\"${nucleusPath}/bin/nucleus\" svc reset-health --system" extra) "macOS extraActivation must reset the SYSTEM health store")
    (assert' (lib.hasInfix "NUCLEUS_NONINTERACTIVE=1 \"${nucleusPath}/bin/nucleus\" svc reset-health --system" extra) "macOS extraActivation reset must mark strict mode")
    (assert' (builtins.all (text: !(lib.hasInfix "/usr/bin/env" text)) [
      extra
      post
    ]) "macOS activation commands must not hardcode /usr/bin/env")
    (assert' (
      builtins.length systemParts == 2
    ) "macOS system activation must call svc reset-health --system exactly once")
    (assert' (
      !(lib.hasInfix "reset-health --user" allText)
    ) "macOS system activation must not reset the USER health store")
    (assert' (
      !(lib.hasInfix "reset-health --system" post)
    ) "macOS postActivation must not run the SYSTEM health reset")
  ];
in
builtins.seq (builtins.deepSeq tests null) {
  success = true;
  testCount = builtins.length tests;
  message = "macOS activation tests passed";
}
