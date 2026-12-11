# PowerShell profile for POSIX hosts.
{
  config,
  lib,
  nucleusApps,
  pkgs,
  repoRoot,
  username,
  managedUsername ? null,
  hostName,
  ...
}:
let
  effectiveUsername = if managedUsername != null then managedUsername else config.home.username;
  overlay = (import ./lib/users-overlay.nix { inherit lib; }).mkUserOverlay {
    inherit effectiveUsername repoRoot;
  };

  managedPaths = import ./lib/managed-paths.nix { inherit pkgs; };
  envVars = import ./lib/env-secrets.nix {
    inherit
      config
      pkgs
      lib
      username
      hostName
      ;
  };

  agentEnv = import ./shell/agent-env-vars.nix;

  # WHY the split: nixpkgs marks sudo Linux-only, and macOS ships its own at
  #   /usr/bin/sudo, which is already on a user session's PATH.
  # WHY it is passed at all: the Home Manager activation runs as this user, so
  #   the installer needs the command to escalate through for a copy it cannot
  #   remove itself. nucleus apply keeps the sudo timestamp alive, so this never
  #   prompts during an apply.
  sudoCommand = if pkgs.stdenv.hostPlatform.isLinux then "${pkgs.sudo}/bin/sudo" else "/usr/bin/sudo";

  # A single-host key resolves to null on other hosts, so the consumer guards on
  # the empty string and stays inert there.
  optionalEnv = value: if value == null then "" else value;

  lockfile = builtins.fromJSON (builtins.readFile ../lockfiles/lockfile.json);

  # A pin is a version string or a {version, hash} object, which is the schema's
  # contract rather than a fallback. A missing pin throws, so a renamed module
  # cannot install an empty spec.
  psgalleryVersion =
    module:
    let
      pin = lockfile.psgallery.${module} or (throw "lockfile.psgallery: no pin for ${module}");
    in
    if builtins.isString pin then pin else pin.version;

  pwshAnalyzerVersion = psgalleryVersion "PSScriptAnalyzer";
  pwshPesterVersion = psgalleryVersion "Pester";
  pwshYamlVersion = psgalleryVersion "powershell-yaml";

  profileContent =
    # check-suppress:config-method: method 4 (runtime embedded) -- init.ps1.in and profile.ps1.in are read at eval time and embedded into the activation block as a literal string. No deployment step needed.
    # WHY the .in extension: both files are templates. Every __TOKEN__ is substituted before the text is written, so neither is a script pwsh ever runs, and a .ps1 name would put it in every PowerShell scan.
    # __NUCLEUS_*__ tokens are Windows-only (substituted by Sync-ShellProfile.ps1); they become empty strings on POSIX.
    # The file-deletion safety block is no longer gated on $IsWindows (it runs on every host); only the rclone/LLVM block stays gated.
    builtins.replaceStrings
      [
        "__MANAGED_PREPEND_PATH__"
        "__MANAGED_APPEND_PATH__"
        "__ENV_CC__"
        "__ENV_CXX__"
        "__ENV_LD__"
        "__ENV_SSH_AUTH_SOCK__"
        "__DEFAULT_DEV_TOOLS_PATH__"
        "__SSH_AGENT_TTY_BIN__"
        "__GPG_CONNECT_AGENT_BIN__"
        "__AGENT_ENV_VAR_NAMES__"
        "__AGENT_DEVIN_POSIX_PATH__"
        "__NUCLEUS_PREPEND_PATH__"
        "__NUCLEUS_APPEND_PATH__"
        "__NUCLEUS_LLVM_BIN_DIR__"
      ]
      [
        managedPaths.toPowerShellPrependSnippet
        managedPaths.toPowerShellAppendSnippet
        (envVars.resolveValue "CC" envVars.currentHost)
        (envVars.resolveValue "CXX" envVars.currentHost)
        (envVars.resolveValue "LD" envVars.currentHost)
        (optionalEnv (envVars.resolveValue "SSH_AUTH_SOCK" envVars.currentHost))
        "${managedPaths.defaultDevTools}"
        # macOS only: the SSH agent block needs the gpg-agent socket there.
        "/usr/bin/tty"
        "${pkgs.gnupg}/bin/gpg-connect-agent"
        (lib.concatStringsSep " " agentEnv.agentEnvVarNames)
        agentEnv.devinPosixPath
        ""
        ""
        ""
      ]
      (builtins.readFile ../scripts/shell/init.ps1.in + builtins.readFile ../scripts/shell/profile.ps1.in)
  # A reference copy for Invoke-ScriptAnalyzer -Settings. PSSA does not
  # auto-discover this path, only a settings file beside the analyzed file.
  ;
in
{
  # CurrentUserCurrentHost, where pwsh looks for the profile.
  home.file.".config/powershell/Microsoft.PowerShell_profile.ps1".text = profileContent;

  # Provisioned PSScriptAnalyzer settings file: Severity filter and ExcludeRules.
  # This is a reference copy that can be passed to Invoke-ScriptAnalyzer
  # via -Settings. PSSA does not auto-discover this path; it only discovers
  # PSScriptAnalyzerSettings.psd1 in the sibling directory of the analyzed file.
  # The CI copies consumed by src/nucleus/core/pssa.py live at
  # scripts/check-PSScriptAnalyzerSettings.psd1 and
  # scripts/test-PSScriptAnalyzerSettings.psd1 (Method 3).
  # Written against the live repo root so repo changes take effect without a
  # rebuild. Must run before protectOutOfStoreSymlinks so the link gets
  # hardened; the writable/immutable decision is owned by managedSymlinkPaths.
  # check-suppress:config-method: method 1 (writable symlink) -- repo changes take effect without rebuild.
  home.activation.seedPwshPsscriptanalyzerSettings = lib.hm.dag.entryAfter [ "linkGeneration" ] ''
    "${nucleusApps.nucleus-utils}/bin/nucleus-utils" symlinks seed-writable \
      "${config.home.homeDirectory}/.config/powershell/PSScriptAnalyzerSettings.psd1" \
      "${overlay.toRepoRelPath (overlay.selectFile "pwsh" "PSScriptAnalyzerSettings.psd1")}" \
  '';

  # Stays imperative: the suite resets module state between runs for isolation
  # and a store path is read-only.
  home.activation.installPwshPester = lib.hm.dag.entryAfter [ "writeBoundary" ] ''
    "${nucleusApps.nucleus-packages}/bin/nucleus-packages install-pwsh-module" \
      "${pkgs.powershell}/bin/pwsh" \
      "Pester" \
      "${pwshPesterVersion}" \
      "${sudoCommand}"
  '';

  # Needed by Invoke-ScriptAnalyzer in src/nucleus/core/pssa.py.
  home.activation.installPwshScriptAnalyzer = lib.hm.dag.entryAfter [ "writeBoundary" ] ''
    "${nucleusApps.nucleus-packages}/bin/nucleus-packages install-pwsh-module" \
      "${pkgs.powershell}/bin/pwsh" \
      "PSScriptAnalyzer" \
      "${pwshAnalyzerVersion}" \
      "${sudoCommand}"
  '';

  # Needed by the DSC validation phase in src/nucleus_check/checks/schema_validation.py.
  home.activation.installPwshYaml = lib.hm.dag.entryAfter [ "writeBoundary" ] ''
    "${nucleusApps.nucleus-packages}/bin/nucleus-packages install-pwsh-module" \
      "${pkgs.powershell}/bin/pwsh" \
      "powershell-yaml" \
      "${pwshYamlVersion}" \
      "${sudoCommand}"
  '';
}
