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
  overlay = (import ../../nucleus/users/overlay.nix { inherit lib; }).mkUserOverlay {
    inherit effectiveUsername repoRoot hostName;
  };

  # Alias/env fragments stay isolated so sort order can be audited on its own.
  shellAliases = import ./aliases.nix { };
  # label.nix mirrors SHELL.name in src/nucleus/core/identity.py.
  shellLabel = import ./label.nix;
  managedPaths = import ../../nucleus/config/managed-paths.nix { inherit pkgs; };
  sopsUtils = import ../../nucleus/config/sops-utils.nix;
  envVarsHelpers = import ../../nucleus/config/env-secrets.nix {
    inherit
      config
      pkgs
      lib
      username
      hostName
      ;
  };

  # AI agent session detection names, shared with pwsh.nix and profile.ps1.in.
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

  activationBundle = pkgs.callPackage ../../nucleus/config/script-tree.nix {
    pythonModules = [
      "nucleus"
      "nucleus_cloud"
      "nucleus_integrations"
      "nucleus_logs"
      "nucleus_macos"
      "nucleus_svc"
      "nucleus_utils"
    ];
  };

in
{
  home.packages = builtins.attrValues nucleusApps;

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
    # The build-tool bans must also stay functions: zsh functions shadow PATH
    # commands and forward to the shared Python dispatcher.
    initContent =
      builtins.replaceStrings
        [
          "__AGENT_ENV_VAR_NAMES__"
          "__AGENT_DEVIN_POSIX_PATH__"
          "__DEFAULT_DEV_TOOLS_PATH__"
          "__MACOS_ICLOUD_HOOKS__"
        ]
        [
          (lib.concatStringsSep " " agentEnv.agentEnvVarNames)
          agentEnv.devinPosixPath
          "${managedPaths.defaultDevTools}"
          (lib.optionalString pkgs.stdenv.hostPlatform.isDarwin ''
            # WHY zsh-only: these configure interactive shell startup hooks, not child processes.
            export NUCLEUS_ICLOUD_EXCLUDED_NAMES=${lib.escapeShellArg (builtins.toJSON iCloudExcludedDirNames)}
            export NUCLEUS_ICLOUD_MANAGED_ROOTS=${lib.escapeShellArg (builtins.toJSON iCloudManagedRoots)}
            _nucleus_zsh_precmd() {
              command nucleus utils shell hook precmd "$PWD"
            }
            add-zsh-hook precmd _nucleus_zsh_precmd
            mkdir() {
              local _nucleus_mkdir_status
              command /bin/mkdir "$@"
              _nucleus_mkdir_status=$?
              if [ "$_nucleus_mkdir_status" -ne 0 ]; then
                return "$_nucleus_mkdir_status"
              fi
              if [ -n "''${NUCLEUS_ICLOUD_EXCLUDED_NAMES:-}" ] && [ -n "''${NUCLEUS_ICLOUD_MANAGED_ROOTS:-}" ]; then
                command nucleus utils shell zsh-mkdir-mark "$PWD" "$@"
                _nucleus_mkdir_status=$?
              fi
              return "$_nucleus_mkdir_status"
            }
          '')
        ]
        (builtins.readFile ../../nucleus_utils/shell/init.zsh);
  };

  # WHY ~/.zshenv: direnv saves and restores the PATH it sees at shell start, so
  # PATH must be complete before ~/.zshrc. Sole declaration site for
  # home.sessionPath; every env var flows through the catalog in
  # src/nucleus/config/env-secrets.nix. pathComponents live in managed-paths.nix.
  home.sessionPath =
    (builtins.map (p: "${config.home.homeDirectory}/${p}") managedPaths.pathComponents.prepend)
    ++ (builtins.map (p: "${config.home.homeDirectory}/${p}") managedPaths.pathComponents.append);

  home.sessionVariables = mergedSessionVariables;

  # 5-day minimum release age plus exact version pinning. Source:
  # https://bun.sh/docs/runtime/bunfig#install
  # Seeded against the LIVE repo root so repo edits apply without a rebuild.
  # check-suppress:config-method: method 1 (writable symlink) -- repo changes take effect without rebuild.
  home.activation.seedBunfig = lib.hm.dag.entryAfter [ "linkGeneration" ] ''
    "${nucleusApps.nucleus}/bin/nucleus" utils symlinks seed-writable \
      "${config.home.homeDirectory}/.bunfig.toml" \
      "${overlay.toRepoRelPath (overlay.selectFile "bun" "bunfig.toml")}" \
  '';

  # Cargo matches cfg(target_os) against the host target, so non-matching
  # sections are silently ignored: Linux uses mold, macOS native ld64, Windows
  # the bundled rust-lld.
  # check-suppress:config-method: method 1 (writable symlink) -- repo changes take effect without rebuild.
  home.activation.seedCargoConfig = lib.hm.dag.entryAfter [ "linkGeneration" ] ''
    "${nucleusApps.nucleus}/bin/nucleus" utils symlinks seed-writable \
      "${config.home.homeDirectory}/.cargo/config.toml" \
      "${overlay.toRepoRelPath (overlay.selectFile "cargo" "config.toml")}" \
  '';

  # nextest runner UI settings.
  # check-suppress:config-method: method 1 (writable symlink) -- repo changes take effect without rebuild.
  home.activation.seedNextestConfig = lib.hm.dag.entryAfter [ "linkGeneration" ] ''
    "${nucleusApps.nucleus}/bin/nucleus" utils symlinks seed-writable \
      "${config.home.homeDirectory}/.config/nextest/config.toml" \
      "${overlay.toRepoRelPath (overlay.selectFile "nextest" "config.toml")}" \
  '';

  # WHY the hook: apple-sdk's setup-hook exports DEVELOPER_DIR, SDKROOT, and
  # NIX_APPLE_SDK_VERSION into the set direnv manages and strips on leave,
  # breaking xcrun. direnv loads lib/*.sh before direnvrc, so the _nix hook in
  # direnvrc replaces nix-direnv's and pipes print-dev-env through the Python
  # filter `nucleus utils shell filter-nix-dev-env`, keeping those lines out.
  # check-suppress:config-method: method 1 (writable symlink) -- cross-platform base config.
  home.activation.seedDirenvrc = lib.hm.dag.entryAfter [ "linkGeneration" ] ''
    "${nucleusApps.nucleus}/bin/nucleus" utils symlinks seed-writable \
      "${config.home.homeDirectory}/.config/direnv/direnvrc" \
      "${overlay.toRepoRelPath (overlay.selectFile "direnv" "direnvrc")}" \
  '';

  # Exact pinning and supply-chain hardening. Sources:
  # https://docs.astral.sh/uv/reference/settings/#add-bounds
  # https://docs.astral.sh/uv/reference/settings/#exclude-newer
  # check-suppress:config-method: method 1 (writable symlink) -- repo changes take effect without rebuild.
  home.activation.seedUvConfig = lib.hm.dag.entryAfter [ "linkGeneration" ] ''
    "${nucleusApps.nucleus}/bin/nucleus" utils symlinks seed-writable \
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
    source = "${activationBundle}/src/nucleus_utils/shell/safe-delete-shim.sh";
    executable = true;
  };
  # The full union of deletion commands across all hosts (Windows-origin commands
  # included), so they are safe on POSIX too. The wrapper names no command itself,
  # so one file serves every name.
  home.file.".local/bin/del" = {
    source = "${activationBundle}/src/nucleus_utils/shell/safe-delete-shim.sh";
    executable = true;
  };
  home.file.".local/bin/rd" = {
    source = "${activationBundle}/src/nucleus_utils/shell/safe-delete-shim.sh";
    executable = true;
  };
  home.file.".local/bin/erase" = {
    source = "${activationBundle}/src/nucleus_utils/shell/safe-delete-shim.sh";
    executable = true;
  };
  home.file.".local/bin/ri" = {
    source = "${activationBundle}/src/nucleus_utils/shell/safe-delete-shim.sh";
    executable = true;
  };
  home.file.".local/bin/rmdir" = {
    source = "${activationBundle}/src/nucleus_utils/shell/safe-delete-shim.sh";
    executable = true;
  };
  home.file.".local/bin/unlink" = {
    source = "${activationBundle}/src/nucleus_utils/shell/safe-delete-shim.sh";
    executable = true;
  };
  home.file.".local/bin/shred" = {
    source = "${activationBundle}/src/nucleus_utils/shell/safe-delete-shim.sh";
    executable = true;
  };

  # Claude Code settings and nucleus plugin marketplace: deploy via writable symlinks (method 1).
  # settings.json carries extraKnownMarketplaces/enabledPlugins for nucleus-prompt-tools;
  # the marketplace and plugin directories must exist after activation so Claude can load them.
  home.activation.seedClaudeSettings = lib.hm.dag.entryAfter [ "linkGeneration" ] ''
    mkdir -p "${config.home.homeDirectory}/.claude/.claude-plugin" "${config.home.homeDirectory}/.claude/plugins"
    "${nucleusApps.nucleus}/bin/nucleus" utils symlinks seed-writable \
      "${config.home.homeDirectory}/.claude/settings.json" \
      "${overlay.toRepoRelPath (overlay.selectFile "claude" "settings.json")}"
    "${nucleusApps.nucleus}/bin/nucleus" utils symlinks seed-writable \
      "${config.home.homeDirectory}/.claude/.claude-plugin/marketplace.json" \
      "${overlay.toRepoRelPath (overlay.selectFile "claude" ".claude-plugin/marketplace.json")}"
    "${nucleusApps.nucleus}/bin/nucleus" utils symlinks seed-writable \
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
        command nucleus utils shell log shell warning 'env_litellm_master_key is empty; LITELLM_MASTER_KEY not exported'
        printf '%s\n' 'nucleus: ${shellLabel.name}: warning: env_litellm_master_key is empty; LITELLM_MASTER_KEY not exported' >&2
      fi
      unset _nucleus_litellm_master_key
    fi
  '';

  # Probes each tool's Nix store binary, skips regeneration when the completion
  # file is newer than the binary, and soft-fails on a non-zero subcommand exit.
  home.activation = {
    installZshCompletions = lib.hm.dag.entryAfter [ "installCargoBinstallPackages" ] ''
      "${nucleusApps.nucleus}/bin/nucleus" utils install-zsh-completions \
        "${pkgs.bat}/bin/bat" \
        "${pkgs.bun}/bin/bun" \
        "${pkgs.fd}/bin/fd" \
        "${pkgs.gh}/bin/gh" \
        "${pkgs.opencode}/bin/opencode" \
        "${pkgs.ruff}/bin/ruff" \
        "${pkgs.rustup}/bin/rustup" \
        "${pkgs.typst}/bin/typst" \
        "${pkgs.uv}/bin/uv" \
        "${../../nucleus_check/completions/zsh}"
    '';
  };
}
