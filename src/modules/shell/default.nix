# Interactive shell configuration shared across all managed hosts. The history
# exclusions (HIST_IGNORE_SPACE, HIST_IGNORE_DUPS) need per-shell equivalents
# when a new shell is added: bash HISTCONTROL=ignorespace:ignoredups, fish
# fish_history ignore-space, nu history.exclude_patterns. cmd.exe has none.
{
  config,
  lib,
  pkgs,
  repoRoot,
  username,
  managedUsername ? null,
  nucleusApps,
  users ? null,
  hostName,
  ...
}:
let
  effectiveUsername = if managedUsername != null then managedUsername else config.home.username;
  overlay = (import ../lib/users-overlay.nix { inherit lib; }).mkUserOverlay {
    inherit effectiveUsername repoRoot hostName;
  };

  # Alias/env fragments stay isolated so sort order can be audited on its own.
  shellAliases = import ./aliases.nix { };
  managedPaths = import ../lib/managed-paths.nix { inherit pkgs; };
  sopsUtils = import ../lib/sops-utils.nix;
  envVarsHelpers = import ../lib/env-secrets.nix {
    inherit
      config
      pkgs
      lib
      username
      hostName
      ;
  };

  # AI agent session detection names, shared with pwsh.nix and Sync-ShellProfile.ps1.
  agentEnv = import ./agent-env-vars.nix;

  mergedSessionVariables = envVarsHelpers.allVars;

  # WHY: iCloud exclusion names and managed roots live in src/users/ so
  # activation and the interactive hooks share one policy. Only Mobile Documents
  # subpaths qualify, since the ignore xattr is a File Provider mechanism and
  # would break aliases like ~/Downloads/iCloud.
  _iCloudCfg =
    let
      currentUser = config.home.username;
      perUser =
        if
          users != null
          && builtins.hasAttr currentUser users
          && builtins.hasAttr "iCloudExclusions" users.${currentUser}
        then
          users.${currentUser}.iCloudExclusions
        else
          { };
      normalizeRoot = root: lib.removeSuffix "/." root;
      sanitizedManagedRoots =
        let
          candidateRoots = map normalizeRoot (perUser.managedRoots or [ ]);
          mobileDocumentsRoots = builtins.filter (
            root: root != "Library/Mobile Documents" && lib.hasPrefix "Library/Mobile Documents/" root
          ) candidateRoots;
        in
        if mobileDocumentsRoots != [ ] then
          mobileDocumentsRoots
        else
          [ "Library/Mobile Documents/com~apple~CloudDocs" ];
    in
    {
      excludedDirNames = perUser.excludedDirNames or [ ];
      managedRoots = sanitizedManagedRoots;
    };

  iCloudExcludedDirNames = _iCloudCfg.excludedDirNames;
  iCloudManagedRoots = _iCloudCfg.managedRoots;

  activationBundle = pkgs.callPackage ../lib/script-tree.nix { };

in
{
  home.packages = builtins.attrValues (
    builtins.removeAttrs nucleusApps [ "nucleus-service-watchdog" ]
  );

  programs.direnv = {
    enable = true;
    nix-direnv.enable = true;
  };

  programs.zoxide = {
    enable = true;
    enableZshIntegration = true;
  };

  programs.zsh = {
    autosuggestion.enable = true; # inline history suggestions
    enable = true;
    enableCompletion = true; # tab completion via compinit
    shellAliases = shellAliases;
    syntaxHighlighting.enable = true; # command colouring (valid = green, etc.)

    # pay-respects needs initContent rather than an alias: `eval "$(pay-respects
    # zsh --alias)"` defines a zsh FUNCTION, and an alias would expand first and
    # leave `f` as a bare binary call that neither fixes nor records the command.
    # The build-tool bans must also stay functions, so they can emit heredoc
    # guidance and pass through in a devShell.
    initContent =
      builtins.replaceStrings
        [
          "__AGENT_ENV_VAR_CHECKS__"
          "__AGENT_DEVIN_PATH__"
          "__DEFAULT_DEV_TOOLS_PATH__"
          "__MACOS_ICLOUD_HOOKS__"
        ]
        [
          (lib.concatStringsSep "\n" (
            map (v: "  [[ -n \"\${${v}:-}\" ]] && return 0") agentEnv.agentEnvVarNames
          ))
          agentEnv.devinPosixPath
          "${managedPaths.defaultDevTools}"
          (lib.optionalString pkgs.stdenv.hostPlatform.isDarwin (
            builtins.replaceStrings
              [ "__ICLOUD_EXCLUDED_NAMES__" "__ICLOUD_MANAGED_ROOTS__" ]
              [
                (lib.concatStringsSep " " (map lib.escapeShellArg iCloudExcludedDirNames))
                (lib.concatStringsSep " " (map lib.escapeShellArg iCloudManagedRoots))
              ]
              (builtins.readFile ../../platforms/macOS/scripts/macos-install-icloud-hooks.zsh)
          ))
        ]
        (builtins.readFile ../../scripts/shell/init.zsh);
  };

  # WHY ~/.zshenv: direnv saves and restores the PATH it sees at shell start, so
  # PATH must be complete before ~/.zshrc. Sole declaration site for
  # home.sessionPath; every env var flows through the catalog in
  # src/modules/lib/env-secrets.nix. pathComponents live in managed-paths.nix.
  home.sessionPath =
    (builtins.map (p: "${config.home.homeDirectory}/${p}") managedPaths.pathComponents.prepend)
    ++ (builtins.map (p: "${config.home.homeDirectory}/${p}") managedPaths.pathComponents.append);

  home.sessionVariables = mergedSessionVariables;

  # 5-day minimum release age plus exact version pinning. Source:
  # https://bun.sh/docs/runtime/bunfig#install
  # Seeded against the LIVE repo root so repo edits apply without a rebuild.
  # check-suppress:config-method: method 1 (writable symlink) -- repo changes take effect without rebuild.
  home.activation.seedBunfig = lib.hm.dag.entryAfter [ "linkGeneration" ] ''
    "${nucleusApps.nucleus-utils}/bin/nucleus-utils" symlinks seed-writable \
      "${config.home.homeDirectory}/.bunfig.toml" \
      "${overlay.toRepoRelPath (overlay.selectFile "bun" "bunfig.toml")}" \
  '';

  # Cargo matches cfg(target_os) against the host target, so non-matching
  # sections are silently ignored: Linux uses mold, macOS native ld64, Windows
  # the bundled rust-lld.
  # check-suppress:config-method: method 1 (writable symlink) -- repo changes take effect without rebuild.
  home.activation.seedCargoConfig = lib.hm.dag.entryAfter [ "linkGeneration" ] ''
    "${nucleusApps.nucleus-utils}/bin/nucleus-utils" symlinks seed-writable \
      "${config.home.homeDirectory}/.cargo/config.toml" \
      "${overlay.toRepoRelPath (overlay.selectFile "cargo" "config.toml")}" \
  '';

  # nextest runner UI settings.
  # check-suppress:config-method: method 1 (writable symlink) -- repo changes take effect without rebuild.
  home.activation.seedNextestConfig = lib.hm.dag.entryAfter [ "linkGeneration" ] ''
    "${nucleusApps.nucleus-utils}/bin/nucleus-utils" symlinks seed-writable \
      "${config.home.homeDirectory}/.config/nextest/config.toml" \
      "${overlay.toRepoRelPath (overlay.selectFile "nextest" "config.toml")}" \
  '';

  # WHY the lib/ override: apple-sdk's setup-hook exports DEVELOPER_DIR, SDKROOT
  # and NIX_APPLE_SDK_VERSION into the set direnv manages and strips on leave,
  # breaking xcrun. Filtering them out of print-dev-env keeps them out of that
  # set. direnv sources lib/*.sh before direnvrc, so the override runs before
  # use_flake sets _nix_direnv_nix.
  # check-suppress:config-method: method 1 (writable symlink) -- cross-platform base config.
  home.activation.seedDirenvrc = lib.hm.dag.entryAfter [ "linkGeneration" ] ''
    "${nucleusApps.nucleus-utils}/bin/nucleus-utils" symlinks seed-writable \
      "${config.home.homeDirectory}/.config/direnv/direnvrc" \
      "${overlay.toRepoRelPath (overlay.selectFile "direnv" "direnvrc")}" \
  '';

  # WHY POSIX only: Windows deploys the base direnvrc without this override.
  # check-suppress:config-method: method 1 (writable symlink) -- POSIX-only; Windows deploys only the base config.
  home.activation.seedDirenvAppleSdkOverride = lib.hm.dag.entryAfter [ "linkGeneration" ] ''
    "${nucleusApps.nucleus-utils}/bin/nucleus-utils" symlinks seed-writable \
      "${config.home.homeDirectory}/.config/direnv/lib/apple-sdk-override.sh" \
      "${overlay.toRepoRelPath (overlay.selectFile "direnv" "lib/apple-sdk-override.sh")}" \
  '';

  # Exact pinning and supply-chain hardening. Sources:
  # https://docs.astral.sh/uv/reference/settings/#add-bounds
  # https://docs.astral.sh/uv/reference/settings/#exclude-newer
  # check-suppress:config-method: method 1 (writable symlink) -- repo changes take effect without rebuild.
  home.activation.seedUvConfig = lib.hm.dag.entryAfter [ "linkGeneration" ] ''
    "${nucleusApps.nucleus-utils}/bin/nucleus-utils" symlinks seed-writable \
      "${config.home.homeDirectory}/.config/uv/uv.toml" \
      "${overlay.toRepoRelPath (overlay.selectFile "uv" "uv.toml")}" \
  '';

  # User-scoped `node` shim resolving to bun. ~/.local/bin is already on the
  # append PATH; init.zsh still blocks an interactive `node`.
  home.file.".local/bin/node" = {
    source = "${managedPaths.nodeShim}/bin/node";
  };

  # Non-interactive deletion defense: one wrapper in ~/.local/bin, deployed under
  # every deletion command name, delegates to safe-rm (kaelzhang) which moves to
  # the OS Trash. Interactive shells override with a blocking function in init.zsh.
  home.file.".local/bin/rm" = {
    source = "${activationBundle}/src/scripts/safe-delete-shim.sh";
    executable = true;
  };
  # The full union of deletion commands across all hosts (Windows-origin commands
  # included), so they are safe on POSIX too. The wrapper names no command itself,
  # so one file serves every name.
  home.file.".local/bin/del" = {
    source = "${activationBundle}/src/scripts/safe-delete-shim.sh";
    executable = true;
  };
  home.file.".local/bin/rd" = {
    source = "${activationBundle}/src/scripts/safe-delete-shim.sh";
    executable = true;
  };
  home.file.".local/bin/erase" = {
    source = "${activationBundle}/src/scripts/safe-delete-shim.sh";
    executable = true;
  };
  home.file.".local/bin/ri" = {
    source = "${activationBundle}/src/scripts/safe-delete-shim.sh";
    executable = true;
  };
  home.file.".local/bin/rmdir" = {
    source = "${activationBundle}/src/scripts/safe-delete-shim.sh";
    executable = true;
  };
  home.file.".local/bin/unlink" = {
    source = "${activationBundle}/src/scripts/safe-delete-shim.sh";
    executable = true;
  };
  home.file.".local/bin/shred" = {
    source = "${activationBundle}/src/scripts/safe-delete-shim.sh";
    executable = true;
  };

  # Claude Code settings and nucleus plugin marketplace: deploy via writable symlinks (method 1).
  # settings.json carries extraKnownMarketplaces/enabledPlugins for nucleus-prompt-tools;
  # the marketplace and plugin directories must exist after activation so Claude can load them.
  home.activation.seedClaudeSettings = lib.hm.dag.entryAfter [ "linkGeneration" ] ''
    mkdir -p "${config.home.homeDirectory}/.claude/.claude-plugin" "${config.home.homeDirectory}/.claude/plugins"
    "${nucleusApps.nucleus-utils}/bin/nucleus-utils" symlinks seed-writable \
      "${config.home.homeDirectory}/.claude/settings.json" \
      "${overlay.toRepoRelPath (overlay.selectFile "claude" "settings.json")}"
    "${nucleusApps.nucleus-utils}/bin/nucleus-utils" symlinks seed-writable \
      "${config.home.homeDirectory}/.claude/.claude-plugin/marketplace.json" \
      "${overlay.toRepoRelPath (overlay.selectFile "claude" ".claude-plugin/marketplace.json")}"
    "${nucleusApps.nucleus-utils}/bin/nucleus-utils" symlinks seed-writable \
      "${config.home.homeDirectory}/.claude/plugins/nucleus-prompt-tools" \
      "${overlay.toRepoRelPath (overlay.selectFile "claude" "plugins/nucleus-prompt-tools")}"
  '';

  # Non-interactive zsh: rm function delegates to safe-rm. .zshenv is sourced
  # by all zsh instances (interactive and non-interactive).
  programs.zsh.envExtra = ''
    rm() { safe-rm "$@"; }
    if [ -r "${sopsUtils.systemSecretPath "env_litellm_master_key"}" ]; then
      _nucleus_litellm_master_key="$(cat ${sopsUtils.systemSecretPath "env_litellm_master_key"} 2>/dev/null)"
      if [ -n "$_nucleus_litellm_master_key" ]; then
        export LITELLM_MASTER_KEY="$_nucleus_litellm_master_key"
      else
        printf '%s\n' 'nucleus: env_litellm_master_key is empty; LITELLM_MASTER_KEY not exported' >&2
      fi
      unset _nucleus_litellm_master_key
    fi
  '';

  # Probes each tool's Nix store binary, skips regeneration when the completion
  # file is newer than the binary, and soft-fails on a non-zero subcommand exit.
  home.activation = {
    installZshCompletions = lib.hm.dag.entryAfter [ "installCargoBinstallPackages" ] ''
      "${nucleusApps.nucleus-utils}/bin/nucleus-utils" install-zsh-completions \
        "${pkgs.bat}/bin/bat" \
        "${pkgs.bun}/bin/bun" \
        "${pkgs.fd}/bin/fd" \
        "${pkgs.gh}/bin/gh" \
        "${pkgs.opencode}/bin/opencode" \
        "${pkgs.ruff}/bin/ruff" \
        "${pkgs.rustup}/bin/rustup" \
        "${pkgs.typst}/bin/typst" \
        "${pkgs.uv}/bin/uv" \
        "${../completions/zsh}"
    '';
  };
}
