# tests/src/nucleus/config/sops-secret-path-tests.nix: one definition of the system
# sops-nix secret path, and every reader agreeing with it.
#
# Run with: nix-instantiate --eval --strict tests/src/nucleus/config/sops-secret-path-tests.nix
let
  inherit (import ../../../lib.nix) all assert';
  repoRoot = ../../../..;
  read = path: builtins.readFile (repoRoot + "/${path}");

  sopsUtils = read "src/nucleus/config/sops-utils.nix";
  agents = read "src/nucleus_utils/agents.nix";
  shell = read "src/nucleus_utils/shell/default.nix";
  profile = read "src/nucleus_utils/shell/profile.ps1.in";
  claude = read "src/users/default/claude/settings.json";

  contains = needle: haystack: builtins.match ".*${needle}.*" haystack != null;
  masterKey = "/run/secrets/env_litellm_master_key";

  tests = builtins.filter (t: t != null) [
    (assert' (contains "systemSecretPath = name: \"/run/secrets/" sopsUtils) "sops-utils must define systemSecretPath as /run/secrets/<name>")
    (assert' (contains "systemSecretPath \"env_litellm_master_key\"" agents) "agents.nix must resolve the master key through systemSecretPath")
    (assert' (
      !(contains "config.sops.secrets ? env_litellm_master_key" agents)
    ) "agents.nix must not read the key from the Home Manager sops scope")
    (assert' (contains "systemSecretPath" shell) "shell/default.nix must resolve the master key through systemSecretPath")
    # WHY a literal substring: the PowerShell profile and the Claude settings are
    # not Nix, so a literal pin is the only way to keep them honest against the
    # helper. Renaming on either side fails here.
    (assert' (contains masterKey profile) "profile.ps1.in must read /run/secrets/env_litellm_master_key")
    (assert' (contains masterKey claude) "claude/settings.json must read /run/secrets/env_litellm_master_key")
  ];
in
{
  inherit tests;
  success = all (test: test == null) tests;
  message = "the system sops secret path has one definition and every reader agrees";
}
