# Declarative ~/.agents directory layout with per-entry symlinks into
# src/users/<username>/agents/ (skills/ managed by installAgentSkills).
# The repo root is baked at build time from $NUCLEUS_REPO_ROOT for out-of-store
# symlink sources and lib runtime-sourcing paths.
#
# Sandbox-runtime (srt) policy: srt is required for coding agents that lack
# built-in protections. Only `pi` runs inside srt, and the wrapper fails loudly
# when srt is missing. `pi-unrestricted` skips the sandbox and needs no srt; the
# long name is deliberate. vscode and cursor have their own protections.
#
# Settings: `~/.srt-settings.json` (method-1 writable symlink from
# `src/users/default/srt/settings.json`, per-user overridable).
{
  config,
  hostName,
  lib,
  nucleusApps,
  pkgs,
  repoRoot,
  ...
}:
let
  effectiveUsername = config.home.username;
  overlay = (import ./lib/users-overlay.nix { inherit lib; }).mkUserOverlay {
    inherit effectiveUsername repoRoot;
  };
  clawhubManifestRelativePath = overlay.toRepoRelPath (
    overlay.selectFile "agents" "clawhub-skills.json"
  );

  managedPaths = import ./lib/managed-paths.nix { inherit pkgs; };
  sopsUtils = import ./lib/sops-utils.nix;
  litellmMasterKeyPath = sopsUtils.systemSecretPath "env_litellm_master_key";

  # Mirrors pwsh.nix.
  lockfile = builtins.fromJSON (builtins.readFile ../lockfiles/lockfile.json);

  # A missing manager or host key is a hard error: an empty set would make
  # zap-style convergence prune installed packages.
  packagesDesired = builtins.fromJSON (builtins.readFile ./packages/desired.json);
  desiredFor =
    manager:
    packagesDesired.${manager}.${hostName}
      or (throw "src/modules/packages/desired.json has no '${manager}' entry for host '${hostName}'");

  superpowersLockfile = lockfile.cursor.superpowers;
  # WHY pkgs.fetchgit, not builtins.fetchGit: builtins.fetchGit evaluates during
  # flake evaluation, so without a content hash Nix must reach the network there,
  # and a single transient failure is recorded in the eval cache. Every later
  # success then trips Nix's impurity detector ("evaluation of cached failed
  # attribute ... unexpectedly succeeded") and the failure is permanent. A pinned
  # pkgs.fetchgit is a fixed-output derivation: evaluation stays offline, and the
  # check pipeline reports the repository rather than this host's network.
  superpowersSrc = pkgs.fetchgit {
    url = superpowersLockfile.source;
    rev = superpowersLockfile.rev;
    hash = superpowersLockfile.hash;
    fetchSubmodules = false;
  };

  activationBundle = pkgs.callPackage ./lib/script-tree.nix { };

  nltkCorpusPin = lockfile.nltk.cmudict;

  # pkgs.fetchurl verifies the SRI hash when the activation is built. The
  # script only unpacks this store path.
  nltkCorpusArchive =
    (pkgs.fetchurl {
      inherit (nltkCorpusPin) url hash;
      name = "cmudict.zip";
    }).outPath;

  # WHY: NLTK's proxied fetch times out and the default ~/nltk_data path is not
  # srt-writable. The corpus is anchored in the per-user root, matching the
  # NLTK_DATA entry in env-secrets.nix.
  nltkDataDir =
    if hostName == "MacBook" then
      "${config.home.homeDirectory}/Library/Application Support/nucleus/corpora/nltk"
    else
      "${config.home.homeDirectory}/.local/share/nucleus/corpora/nltk";

  # WHY: merge-harness-models.py imports PyYAML, which the bare python3 attr
  # does not carry. The check pipeline already depends on the same package set.
  harnessModelsPython = import ./lib/python-env.nix { inherit pkgs; };

in
{
  # WHY: OpenCode discovers global agents under ~/.config/opencode/agents and
  # global commands under ~/.config/opencode/commands, both bridged to the
  # shared agent-asset tree in ~/.agents/. linkGeneration rewrites these paths on
  # every apply, hence the unprotect/protect pairing around it.
  home.file = {
    ".config/opencode/agents".source =
      config.lib.file.mkOutOfStoreSymlink "${config.home.homeDirectory}/.agents/agents";
    ".config/opencode/commands".source =
      config.lib.file.mkOutOfStoreSymlink "${config.home.homeDirectory}/.agents/prompts";
  };

  home.activation.unprotectOpencodeSymlinks = lib.hm.dag.entryBefore [ "linkGeneration" ] ''
    "${nucleusApps.nucleus-utils}/bin/nucleus-utils" symlinks unprotect "agents.nix" "$HOME/.config/opencode/agents"
    "${nucleusApps.nucleus-utils}/bin/nucleus-utils" symlinks unprotect "agents.nix" "$HOME/.config/opencode/commands"
  '';

  home.activation.protectOpencodeSymlinks = lib.hm.dag.entryAfter [ "linkGeneration" ] ''
    "${nucleusApps.nucleus-utils}/bin/nucleus-utils" symlinks protect "agents.nix" "$HOME/.config/opencode/agents"
    "${nucleusApps.nucleus-utils}/bin/nucleus-utils" symlinks protect "agents.nix" "$HOME/.config/opencode/commands"
  '';

  # check-suppress:config-method: method 4 (activation script manages whole-directory symlinks) -- the agents/
  # config directory is deployed via symlink-agent-config.sh which creates per-entry
  # symlinks in ~/.agents/. No Nix-level deployment needed; the scripts read
  # directly from the repo tree at activation time.
  home.activation = {
    # Method-1 writable symlink so the plugin can be edited without a rebuild.
    # v2 loads a plugin directory with a `server.js` entrypoint (and optional
    # `tui.js`); seed the directory into both global plugin locations so config
    # and auto-discovery can find it.
    seedOpencodeNotifyPlugin = lib.hm.dag.entryAfter [ "linkGeneration" ] ''
      "${nucleusApps.nucleus-utils}/bin/nucleus-utils" symlinks seed-writable \
        "$HOME/.opencode/plugins/harness-notify" \
        "${overlay.toRepoRelPath (overlay.selectFile "opencode" "plugins/harness-notify")}" \
        "${hostName}"
      mkdir -p "$HOME/.config/opencode/plugins"
      "${nucleusApps.nucleus-utils}/bin/nucleus-utils" symlinks seed-writable \
        "$HOME/.config/opencode/plugins/harness-notify" \
        "${overlay.toRepoRelPath (overlay.selectFile "opencode" "plugins/harness-notify")}" \
        "${hostName}"
    '';

    # Method-1 writable symlink for the prompt-tools v2 TUI plugin directory.
    seedOpencodePromptToolsPlugin = lib.hm.dag.entryAfter [ "linkGeneration" ] ''
      "${nucleusApps.nucleus-utils}/bin/nucleus-utils" symlinks seed-writable \
        "$HOME/.opencode/plugins/prompt-tools" \
        "${overlay.toRepoRelPath (overlay.selectFile "opencode" "plugins/prompt-tools")}" \
        "${hostName}"
      mkdir -p "$HOME/.config/opencode/plugins"
      "${nucleusApps.nucleus-utils}/bin/nucleus-utils" symlinks seed-writable \
        "$HOME/.config/opencode/plugins/prompt-tools" \
        "${overlay.toRepoRelPath (overlay.selectFile "opencode" "plugins/prompt-tools")}" \
        "${hostName}"
    '';

    # skills/ is excluded because installAgentSkills manages it, so fetched
    # ClawHub downloads land in a real, untracked directory.
    symlinkAgentConfig = lib.hm.dag.entryAfter [ "linkGeneration" ] ''
      "${activationBundle}/src/scripts/agents/symlink-agent-config.sh" \
        "${repoRoot}" "${effectiveUsername}" \
        "${nucleusApps.nucleus-utils}/bin/nucleus-utils"
    '';

    # The skills/ tree is a real directory, so bundled per-skill symlinks can
    # coexist with fetched real dirs and ClawHub writes never land in the tracked
    # repo tree. A name collision with a fetched skill fails fast.
    installAgentSkills = lib.hm.dag.entryAfter [ "symlinkAgentConfig" ] ''
      "${activationBundle}/src/scripts/agents/install-agent-skills.sh" \
        "${repoRoot}" "${effectiveUsername}" "" \
        "${nucleusApps.nucleus-utils}/bin/nucleus-utils"
    '';

    # The writing-lint skill needs corpora/cmudict under NLTK_DATA. The script
    # unpacks the fetched archive and skips work on repeated applies.
    provisionNltkCorpus = lib.hm.dag.entryAfter [ "installAgentSkills" ] ''
      "${activationBundle}/src/scripts/agents/provision-nltk-corpus.sh" \
        "${nltkDataDir}" \
        "${pkgs.coreutils}/bin/sha256sum" \
        "${pkgs.unzip}/bin/unzip" \
        "${nltkCorpusArchive}"
    '';

    # Pi discovers skills natively from ~/.agents/skills/, so none is symlinked.
    #
    # Why after installAgentSkills: the extensions/ and pi-settings.json
    # entries come from symlink-agent-config.sh, which runs earlier.
    symlinkPiAgentConfig = lib.hm.dag.entryAfter [ "installAgentSkills" ] ''
      "${activationBundle}/src/scripts/agents/symlink-pi-agent-config.sh" \
        "${repoRoot}" "${effectiveUsername}" "${nucleusApps.nucleus-utils}/bin/nucleus-utils"
    '';

    # Only packages absent from nixpkgs and cargo-binstall are managed here
    # (install preference: nixpkgs > cargo binstall > cargo > bun > uv).
    #
    # Why the node-gyp toolchain args: allowlisted packages run lifecycle
    # scripts, and bun rebuilds a native dependency through node-gyp when it
    # cannot use the shipped prebuild. The activation PATH carries neither a
    # Python interpreter nor make, so gyp's find-python step would abort the
    # whole activation.
    installBunPackages = lib.hm.dag.entryAfter [ "installAgentSkills" ] ''
      "${nucleusApps.nucleus-packages}/bin/nucleus-packages install-bun-packages" \
        "${pkgs.jq}/bin/jq" \
        "${pkgs.bun}/bin/bun" \
        "${pkgs.gawk}/bin/awk" \
        "${pkgs.node-gyp}/bin/node-gyp" \
        "${pkgs.python3}/bin/python3" \
        "${pkgs.gnumake}/bin/make" \
        '${builtins.toJSON (desiredFor "bun")}'
    '';

    # Why after installBunPackages: pi spawns the bare command "bun" for every
    # npm: install (npmCommand in src/users/default/pi/settings.json), so bun's
    # directory must be on the child PATH, not only callable by path.
    installPiPackages = lib.hm.dag.entryAfter [ "installBunPackages" ] ''
      "${nucleusApps.nucleus-packages}/bin/nucleus-packages install-pi-packages" \
        "${pkgs.jq}/bin/jq" \
        "${pkgs.pi-coding-agent}/bin/pi" \
        "${pkgs.gawk}/bin/awk" \
        "${pkgs.gnused}/bin/sed" \
        '${builtins.toJSON (desiredFor "pi")}' \
        "${pkgs.bun}/bin"
    '';

    # Only tools absent from nixpkgs, cargo-binstall, and bun are managed here
    # (install preference: nixpkgs > cargo binstall > cargo > bun > uv).
    installUvTools = lib.hm.dag.entryAfter [ "installBunPackages" ] ''
      "${nucleusApps.nucleus-packages}/bin/nucleus-packages install-uv-tools" \
        "${pkgs.uv}/bin/uv" \
        "${pkgs.gawk}/bin/awk" \
        "${pkgs.gnugrep}/bin/grep" \
        "${pkgs.jq}/bin/jq" \
        '${builtins.toJSON (desiredFor "uv")}'
    '';

    # rustup default is none so rust-toolchain.toml stays authoritative.
    # Why after linkGeneration: must run before installCargoBinstallPackages.
    initRustup = lib.hm.dag.entryAfter [ "linkGeneration" ] ''
      "${nucleusApps.nucleus-packages}/bin/nucleus-packages init-rustup" \
        "${pkgs.rustup}/bin/rustup" \
        "${pkgs.jq}/bin/jq"
    '';

    # Uses the nixpkgs cargo store path for list/uninstall; probing
    # ~/.cargo/bin at runtime is prohibited.
    #
    # Why after initRustup: the stable toolchain backs cargo-binstall's
    # compilation fallback. Unified with Windows Invoke-RustupSetup and
    # Invoke-CargoBinstallSetup.
    installCargoBinstallPackages = lib.hm.dag.entryAfter [ "initRustup" ] ''
      "${nucleusApps.nucleus-packages}/bin/nucleus-packages install-cargo-binstall-packages" \
        "${pkgs.jq}/bin/jq" \
        "${pkgs.gawk}/bin/awk" \
        '${builtins.toJSON (desiredFor "cargo-binstall")}' \
        "${pkgs.cargo}/bin/cargo" \
        "${pkgs.cargo-binstall}/bin/cargo-binstall" \
        "${pkgs.sccache}/bin/sccache"
    '';

    # Why after installBunPackages: ClawHub arrives with it. Skill sync is
    # additive, so a missing skill is not a failed system state.
    syncClawhubSkills = lib.hm.dag.entryAfter [ "installBunPackages" ] ''
      "${activationBundle}/src/scripts/agents/sync-clawhub-skills.sh" \
        "${pkgs.jq}/bin/jq" \
        "${managedPaths.toShellPrependGuard}" \
        "${managedPaths.toShellAppendGuard}" \
        "${clawhubManifestRelativePath}" \
        "$HOME/${builtins.elemAt managedPaths.pathComponents.append 0}/clawhub"
    '';

    # builtins.fetchGit checks the pinned rev out into the store at build time;
    # activation only creates the symlink. A missing plugin is not a failed
    # system state.
    symlinkSuperpowersPlugin = lib.hm.dag.entryAfter [ "linkGeneration" ] ''
      "${activationBundle}/src/scripts/agents/symlink-superpowers-plugin.sh" \
        "${superpowersSrc}"
    '';

    # Layered after the bundled skills, and after the plugin symlink so its
    # skills directory resolves.
    symlinkSuperpowersSkills =
      lib.hm.dag.entryAfter [ "installAgentSkills" "symlinkSuperpowersPlugin" ]
        ''
          "${activationBundle}/src/scripts/agents/install-agent-skills.sh" \
            "${repoRoot}" "${effectiveUsername}" \
            "${superpowersSrc}/skills" \
            "${nucleusApps.nucleus-utils}/bin/nucleus-utils"
        '';

    # OpenCode is not installed on every host, so this step is best-effort.
    symlinkSuperpowersForOpencode =
      lib.hm.dag.entryAfter [ "linkGeneration" "symlinkSuperpowersPlugin" ]
        ''
          "${activationBundle}/src/scripts/agents/symlink-superpowers-for-opencode.sh"
        '';

    # WHY: a harness whose install is disabled has no config directory, so the
    # bundle script reports and skips it instead of creating an empty stub.
    provisionHarnessModels =
      lib.hm.dag.entryAfter
        [
          "symlinkAgentConfig"
          "symlinkPiAgentConfig"
          "symlinkVscodeConfig"
          "seedClaudeSettings"
        ]
        ''
          "${activationBundle}/src/scripts/agents/provision-harness-models.sh" \
            "${harnessModelsPython}/bin/python3" \
            "${pkgs.jq}/bin/jq" \
            "${repoRoot}" \
            "${repoRoot}/src/modules/configs/harness-models.json" \
            "${hostName}" \
            "${config.home.homeDirectory}" \
            "${litellmMasterKeyPath}"
        '';

    # WHY: rv is a Windows-first gap fallback. When the POSIX gap manifest has
    # no dependencies the provisioner no-ops; when it does, the committed
    # rv.lock makes the sync deterministic.
    provisionRvPackages = lib.hm.dag.entryAfter [ "provisionHarnessModels" ] ''
      "${activationBundle}/src/scripts/agents/provision-rv-packages.sh" \
        "${repoRoot}/src/lockfiles/rv"
    '';

    # WHY: macOS sops-nix materializes secrets from an async LaunchAgent, so
    # entryAfter does not guarantee the file exists at read time. entryBetween
    # lists BEFORE first: this runs before provisionHarnessModels and after
    # setupLaunchAgents (which copies the plist in before bootstrap) and sops-nix.
    # setupLaunchAgents is absent on Linux, where sops-nix runs synchronously.
    # home-manager modules/lib/dag.nix: entryBetween = before: after: data: ...
    waitForLitellmMasterKey =
      lib.hm.dag.entryBetween [ "provisionHarnessModels" ] [ "setupLaunchAgents" "sops-nix" ]
        ''
          "${activationBundle}/src/scripts/secrets/wait-for-sops-secrets.sh" \
            ${lib.escapeShellArg litellmMasterKeyPath}
        '';

  };
}
