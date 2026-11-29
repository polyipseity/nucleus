# src/modules/hermes-agent.nix: Nucleus wrapper for upstream hermes-agent Home Manager module.
#
# Wraps upstream's `programs.hermes-agent` and `services.hermes-agent`. API keys
# go in the per-user env-secrets.json with consumers: ["hermes-agent"] plus the
# matching SOPS entries.
{
  config,
  lib,
  pkgs,
  hostName,
  hermes-agent,
  repoRoot,
  ...
}:
let
  sopsUtils = import ./lib/sops-utils.nix;
  inherit (sopsUtils) parseSopsKeys;

  # Secret selection and coverage auditing live in a pure library so both rules
  # are fixture-testable without a NixOS evaluation.
  hermesSecretUtils = import ./lib/hermes-secrets.nix;

  # Resolves the bridge plugin through the shared per-user overlay contract.
  overlay = (import ./lib/users-overlay.nix { inherit lib; }).mkUserOverlay {
    effectiveUsername = config.home.username;
    inherit repoRoot hostName;
  };

  # Shared activation-script bundle (same derivation every activation block uses).
  activationBundle = pkgs.callPackage ./lib/script-tree.nix { };

  # homeManagerModules.default is a standard HM module {config, lib, ...}.
  upstreamModule = hermes-agent.homeManagerModules.default;

  # Upstream's `full` package is `minimal.override` with the dependency-group list
  # written inline in `nix/packages.nix` and exported nowhere, so read it back by
  # evaluating that file with a stubbed flake-parts context. The host's real
  # stdenv is passed through so upstream's own `isLinux` test resolves for the
  # target platform and the extracted list already carries `matrix`; isLinux is
  # shadowed to silence the deprecated alias.
  upstreamFullDependencyGroups =
    ((import "${hermes-agent}/nix/packages.nix" { inherit (hermes-agent) inputs; }).perSystem {
      pkgs = {
        callPackage = _file: _args: { override = newArgs: newArgs.extraDependencyGroups or [ ]; };
        stdenv = pkgs.stdenv // {
          isLinux = pkgs.stdenv.hostPlatform.isLinux;
        };
      };
      inherit lib;
      inputs = { };
      inputs' = {
        npm-lockfile-fix = {
          packages.default = null;
        };
      };
    }).packages.default;

  # Resolved through the user registry, so a per-user env-secrets.json overrides
  # the default domain by the shared contract. System secrets are separate.
  allUsers = import ./lib/users-registry.nix {
    lib = pkgs.lib;
    repoRoot = ../..;
    inherit hostName;
  };
  userRecord = allUsers.${config.home.username} or { };
  userSecrets = userRecord.envSecrets or { };

  # WHY `or [ ]`: keeps this total so the assertion reports a missing domain with
  # its own message instead of a raw attribute error.
  hermesSecretGroups = hermesSecretUtils.selectHermesSecrets (userSecrets.secrets or [ ]);
  hermesSecrets = hermesSecretGroups.all;

  # Resolve SOPS file paths per sopsSource.
  sopsFileForEntry =
    entry:
    if entry.sopsSource == "system" then
      ../secrets/system.yml
    else
      ../secrets/users + "/${config.home.username}.yml";

  # A group is checked against its own file, and only when it has entries, since
  # an absent file is otherwise indistinguishable from an empty one.
  hermesSystemSecrets = hermesSecretGroups.system;
  hermesUserSecrets = hermesSecretGroups.user;

  systemSopsFile = ../secrets/system.yml;
  userSopsFile = ../secrets/users + "/${config.home.username}.yml";

  hermesSystemSopsKeys =
    if hermesSystemSecrets != [ ] && builtins.pathExists systemSopsFile then
      parseSopsKeys systemSopsFile
    else
      [ ];
  hermesUserSopsKeys =
    if hermesUserSecrets != [ ] && builtins.pathExists userSopsFile then
      parseSopsKeys userSopsFile
    else
      [ ];

  missingKeys =
    (hermesSecretUtils.auditHermesSecrets {
      groups = hermesSecretGroups;
      systemKeys = hermesSystemSopsKeys;
      userKeys = hermesUserSopsKeys;
    }).all;

  # WHY two templates: both profiles read their own `.env`, and upstream's
  # `environmentFiles` rewrites the CLI `.env` on every activation. Rendering
  # each template straight to its profile keeps the two files independent.
  hermesCliEnvTemplate = "hermes-env";
  hermesGatewayEnvTemplate = "hermes-gateway-env";
  hermesCliEnvPath = "${config.home.homeDirectory}/.hermes/.env";
  hermesGatewayEnvPath = "${config.home.homeDirectory}/.hermes/profiles/gateway/.env";
  hermesEnvContent = hermesSecretUtils.renderHermesEnv config.sops.placeholder hermesUserSecrets;

  # Plain sh, passed to sh -s so activation needs no extra script file. The
  # layout test extracts this block and runs it against a temp profile tree.
  hermesSkillsShell = ''
    # hermes-skills-shell-begin
    # shellcheck shell=sh
    # Args: <registry> <cli-skills> <gateway-skills> <allow-builtin> <seed> <rip> <jq> <host>
    set -eu
    registry_path=$1
    cli_skills=$2
    gateway_skills=$3
    allow_builtin=$4
    seed_tool=$5
    rip_tool=$6
    jq_tool=$7
    host_name=$8

    cli_root=$(dirname "$cli_skills")
    gateway_root=$(dirname "$gateway_skills")

    # WHY: the previous layout linked the whole overlay tree. A writable profile
    # directory is needed so upstream seeding and suppression stay local.
    if [ -L "$cli_skills" ]; then
      "$rip_tool" -f -- "$cli_skills"
    fi
    if [ -L "$gateway_skills" ]; then
      "$rip_tool" -f -- "$gateway_skills"
    fi
    mkdir -p "$cli_skills" "$gateway_skills"

    # ref: hermes-agent 0.21.5 tools/skills_sync.py:71,368 -- marker presence is the opt-out
    for profile_root in "$cli_root" "$gateway_root"; do
      marker="$profile_root/.no-bundled-skills"
      if [ "$allow_builtin" = true ]; then
        if [ -e "$marker" ] || [ -L "$marker" ]; then
          "$rip_tool" -f -- "$marker"
        fi
      else
        mkdir -p "$profile_root"
        printf '%s\n' 'This profile opted out of bundled-skill seeding.' 'Delete this file to re-enable sync.' > "$marker"
      fi
    done

    blacklist_names=$("$jq_tool" -r '.blacklist.names[]' "$registry_path")
    blacklist_categories=$("$jq_tool" -r '.blacklist.categories[]' "$registry_path")

    is_blacklisted() {
      candidate_name=$1
      candidate_category=$2
      for blocked in $blacklist_names; do
        if [ "$candidate_name" = "$blocked" ]; then
          return 0
        fi
      done
      for blocked in $blacklist_categories; do
        if [ "$candidate_category" = "$blocked" ]; then
          return 0
        fi
      done
      return 1
    }

    # ref: hermes-agent 0.21.5 tools/skill_usage.py:194,755 -- sync reads .curator_suppressed
    record_suppressed() {
      suppress_root=$1
      suppress_name=$2
      suppress_file="$suppress_root/.curator_suppressed"
      if [ -f "$suppress_file" ] && grep -Fxq "$suppress_name" "$suppress_file"; then
        return 0
      fi
      temp_file="$suppress_root/.curator_suppressed.tmp"
      {
        if [ -f "$suppress_file" ]; then
          cat "$suppress_file"
        fi
        printf '%s\n' "$suppress_name"
      } | sort -u > "$temp_file"
      mv "$temp_file" "$suppress_file"
    }

    # ref: hermes-agent 0.21.5 tools/skills_tool.py:126 -- category is the first path part
    prune_profile() {
      skills_root=$1
      for skill_md in "$skills_root"/*/SKILL.md; do
        if [ ! -f "$skill_md" ]; then
          continue
        fi
        skill_dir=$(dirname "$skill_md")
        if [ -L "$skill_dir" ]; then
          continue
        fi
        skill_name=$(basename "$skill_dir")
        if is_blacklisted "$skill_name" ""; then
          record_suppressed "$skills_root" "$skill_name"
          "$rip_tool" -f -- "$skill_dir"
        fi
      done
      for skill_md in "$skills_root"/*/*/SKILL.md; do
        if [ ! -f "$skill_md" ]; then
          continue
        fi
        skill_dir=$(dirname "$skill_md")
        category_dir=$(dirname "$skill_dir")
        if [ -L "$category_dir" ] || [ -L "$skill_dir" ]; then
          continue
        fi
        category_name=$(basename "$category_dir")
        skill_name=$(basename "$skill_dir")
        if is_blacklisted "$skill_name" "$category_name"; then
          record_suppressed "$skills_root" "$skill_name"
          "$rip_tool" -f -- "$skill_dir"
        fi
      done
    }

    "$jq_tool" -r '.links[] | .name + " " + .source' "$registry_path" | while IFS=' ' read -r link_name link_source; do
      if [ -z "$link_name" ]; then
        continue
      fi
      stale="$cli_skills/$link_name-reference"
      if [ -L "$stale" ]; then
        "$rip_tool" -f -- "$stale"
      fi
      if is_blacklisted "$link_name" ""; then
        for profile_skills in "$cli_skills" "$gateway_skills"; do
          if [ -L "$profile_skills/$link_name" ]; then
            "$rip_tool" -f -- "$profile_skills/$link_name"
          fi
        done
        record_suppressed "$cli_skills" "$link_name"
        record_suppressed "$gateway_skills" "$link_name"
        continue
      fi
      "$seed_tool" "$cli_skills/$link_name" "$link_source" "$host_name"
      "$seed_tool" "$gateway_skills/$link_name" "$link_source" "$host_name"
    done

    prune_profile "$cli_skills"
    prune_profile "$gateway_skills"
    # hermes-skills-shell-end
  '';

  # Plain sh, passed to sh -s so activation needs no extra script file. The
  # layout test extracts this block and runs it against a temp Hermes home.
  hermesRestoreShell = ''
    # hermes-restore-shell-begin
    # shellcheck shell=sh
    # Args: <hermes-home> <restore-helper>
    set -eu
    hermes_home=$1
    restore_helper=$2
    if [ ! -f "$hermes_home/state.db" ]; then
      # A first-provision host may have no archive and no CLI yet. Notice that
      # case and let the rest of activation seed; the helper keeps its own hard
      # errors when a person invokes it directly.
      backup_dir="$HOME/data/hermes-agent/backups"
      has_archive=false
      for archive in "$backup_dir"/hermes-backup-full-*.zip; do
        if [ -f "$archive" ]; then
          has_archive=true
          break
        fi
      done
      if [ "$has_archive" = true ] && command -v hermes >/dev/null; then
        "$restore_helper"
      else
        printf '%s\n' 'hermes-agent: no full archive or hermes CLI; skipping restore and continuing to seed'
      fi
    fi
    # hermes-restore-shell-end
  '';

  # WHY: the registry passes three arguments, and the host name is unused by
  # this local linker. NUCLEUS_REPO_ROOT must be the live checkout, not a
  # store path, so the deployed link stays writable.
  hermesSkillsSeeder = pkgs.writeNucleusShellApplication {
    name = "hermes-skills-seed";
    runtimeInputs = [ pkgs.coreutils ];
    text = ''
      : "''${NUCLEUS_REPO_ROOT:?NUCLEUS_REPO_ROOT must point at the live checkout}"
      mkdir -p "$(dirname "$1")"
      ln -sfn "$NUCLEUS_REPO_ROOT/$2" "$1"
    '';
  };
in
{

  # WHY a separate imported module: this module's top level stays config-only,
  # as it was before the option was added, so Nix accepts its activation keys.
  imports = [
    upstreamModule
    {
      options.hermesSkills.allowBuiltinSkills = lib.mkOption {
        type = lib.types.bool;
        default = true;
        description = "Whether Hermes seeds its bundled skills into the active profiles.";
      };
    }
  ];

  # Assert declared hermes secret key names exist in the SOPS file.
  assertions = [
    {
      assertion = missingKeys == [ ];
      message =
        "hermes-agent: keys missing from SOPS file: " + builtins.concatStringsSep ", " missingKeys;
    }
    {
      assertion = lib.elem "voice" upstreamFullDependencyGroups;
      message = "hermes-agent: could not read upstream's `full` dependency-group list — nix/packages.nix layout changed";
    }
    {
      # The registry tolerates an absent domain file, so without this assertion a
      # moved or renamed default catalog would silently wire no secrets.
      assertion = userSecrets ? secrets;
      message = "hermes-agent: no merged env-secrets domain for '${config.home.username}' — src/users/default/env-secrets.json is missing or has no 'secrets' key";
    }
  ];

  # Declare SOPS secrets for all hermes-consumed keys.
  sops.secrets = builtins.listToAttrs (
    map (entry: {
      name = entry.name;
      value = {
        sopsFile = sopsFileForEntry entry;
        mode = "0400";
      };
    }) hermesSecrets
  );

  # WHY: macOS sops-nix materializes secrets from an async LaunchAgent, so
  # entryAfter does not guarantee the file exists at read time. entryBetween
  # lists BEFORE first: this runs before hermesAgentSetup and after
  # setupLaunchAgents (which copies the plist in before bootstrap) and sops-nix.
  # setupLaunchAgents is absent on Linux, where sops-nix runs synchronously.
  home.activation.waitForHermesSecrets = lib.mkIf (hermesSecrets != [ ]) (
    lib.hm.dag.entryBetween [ "hermesAgentSetup" ] [ "setupLaunchAgents" "sops-nix" ] ''
      "${activationBundle}/src/scripts/secrets/wait-for-sops-secrets.sh" \
        ${lib.escapeShellArg hermesCliEnvPath} \
        ${lib.escapeShellArg hermesGatewayEnvPath}
    ''
  );

  # sops-nix defines `config.sops.placeholder` only while templates are
  # non-empty, so these templates also make the placeholder map exist. Skipped
  # wholesale when no secret is declared, since an empty template is fatal.
  sops.templates = lib.optionalAttrs (hermesSecrets != [ ]) {
    ${hermesCliEnvTemplate} = {
      path = hermesCliEnvPath;
      mode = "0600";
      content = hermesEnvContent;
    };
    ${hermesGatewayEnvTemplate} = {
      path = hermesGatewayEnvPath;
      mode = "0600";
      content = hermesEnvContent;
    };
  };

  # ── Nucleus-level configuration ──────────────────────────────────────

  programs.hermes-agent.enable = lib.mkDefault true;

  services.hermes-agent = {
    enable = lib.mkDefault true;

    # Hermes gates user plugins on `plugins.enabled`, and `settings` is written to
    # config.yaml, independent of whether the gateway runs here.
    settings.plugins.enabled = [ "harness-bridge" ];

    # Upstream builds `hermes gateway` and appends extraArgs
    # (nix/moduleCommon.nix gatewayArgv). `--profile` is consumed before argparse
    # wherever it appears in argv (hermes_cli/_parser.py, main.py), so this argv
    # runs `gateway run --replace` against profiles/gateway.
    extraArgs = [
      "--profile"
      "gateway"
      "run"
      "--replace"
    ];

    # WHY drop `voice`: its ML closure builds from source for 30-80 min each on
    # aarch64-darwin with no binary cache, and upstream's overlay is a pure alias
    # so nucleus cannot substitute wheels. Removing it from upstream's own list
    # tracks upstream's integrations instead of freezing a copy here.
    extraDependencyGroups = lib.remove "voice" upstreamFullDependencyGroups;
  };

  services.hermes-agent.settings.terminal.backend = "local";
  services.hermes-agent.settings.approvals.mode = "smart";
  services.hermes-agent.gateway.enable =
    hostName == "MacBook" || hostName == "NixOS" || hostName == "Windows";

  # SOPS renders both .env templates directly, so their parent directories must
  # exist before the sops-nix activation entry. Skills directories are created
  # later by the registry linker so old whole-tree links can be replaced.
  # WHY guard before mkdir: the old ~/.hermes -> ~/data/hermes-agent symlink
  # would silently carry writable links into the data tree. This is a guard,
  # not migration logic; the operator moves the old link aside.
  home.activation.prepareHermesProfileDirs = lib.mkIf config.programs.hermes-agent.enable (
    lib.hm.dag.entryBefore [ "sops-nix" ] ''
      if [ -L "$HOME/.hermes" ]; then
        printf '%s\n' "hermes-agent: $HOME/.hermes is a symlink; move it aside and re-apply" >&2
        exit 1
      fi
      mkdir -p "${config.home.homeDirectory}/.hermes" \
        "${config.home.homeDirectory}/.hermes/profiles/gateway"
    ''
  );

  # WHY: Hermes reads config.yaml at these upstream paths; the repo sources
  # are config.yml. The deployed names stay writable symlinks into the live
  # repo so Hermes edits land in the per-user overlay. SOUL.md is a real local
  # file, seeded only when absent, because it can hold operator secrets.
  # hermesAgentSetup still merges the Nix settings into config.yaml afterward.
  home.activation.seedHermesUserConfig = lib.mkIf config.programs.hermes-agent.enable (
    lib.hm.dag.entryBetween [ "hermesAgentSetup" ] [ "prepareHermesProfileDirs" "linkGeneration" ] ''
      printf '%s\n' ${lib.escapeShellArg hermesRestoreShell} |
        sh -s -- "$HOME/.hermes" "${activationBundle}/src/scripts/agents/hermes-restore.sh"

      _seed="${activationBundle}/src/scripts/configs/seed-writable-symlink.sh"
      "$_seed" "$HOME/.hermes/config.yaml" \
        "${overlay.toRepoRelPath (overlay.selectFile "hermes" "config.yml")}" "${hostName}"
      "$_seed" "$HOME/.hermes/profiles/gateway/config.yaml" \
        "${overlay.toRepoRelPath (overlay.selectFile "hermes" "profiles/gateway/config.yml")}" "${hostName}"

      _seed_local() {
        _target=$1
        _source=$2
        if [ -e "$_target" ] || [ -L "$_target" ]; then
          return 0
        fi
        mkdir -p "$(dirname "$_target")"
        "${pkgs.coreutils}/bin/cp" "$_source" "$_target"
      }
      _seed_local "$HOME/.hermes/SOUL.md" "${overlay.selectFile "hermes" "SOUL.md"}"
      _seed_local "$HOME/.hermes/profiles/gateway/SOUL.md" "${overlay.selectFile "hermes" "SOUL.md"}"

      . "${activationBundle}/src/scripts/lib/lib.sh"
      _hermes_live_root="$(derive_repo_root)" || exit 1
      export NUCLEUS_REPO_ROOT="$_hermes_live_root"

      # check-suppress:config-method: method 4 (runtime direct read) -- the registry is read from the live checkout at activation so both profiles see edits without a rebuild
      printf '%s\n' ${lib.escapeShellArg hermesSkillsShell} |
        sh -s -- \
          "${repoRoot}/src/modules/configs/hermes-skills.json" \
          "$HOME/.hermes/skills" \
          "$HOME/.hermes/profiles/gateway/skills" \
          ${if config.hermesSkills.allowBuiltinSkills then "true" else "false"} \
          "${hermesSkillsSeeder}/bin/nucleus-hermes-skills-seed" \
          "${pkgs.rip2}/bin/rip" \
          "${pkgs.jq}/bin/jq" \
          "${hostName}"

      # The gateway mounts the live checkout through $HERMES_HOME/repo.
      ln -sfn "$_hermes_live_root" "$HOME/.hermes/repo"
    ''
  );

  # The plugin link points at the live checkout so edits need no rebuild.
  home.activation.seedHermesHarnessBridgePlugin = lib.mkIf config.programs.hermes-agent.enable (
    lib.hm.dag.entryAfter [ "linkGeneration" ] ''
      . "${activationBundle}/src/scripts/lib/lib.sh"
      _live_root="$(derive_repo_root)" || exit 1
      _bridge_source="$_live_root/${overlay.toRepoRelPath (overlay.selectFile "hermes" "plugins/harness-bridge")}"
      _bridge_link="$HOME/.hermes/plugins/harness-bridge"
      if [ -e "$_bridge_link" ] && [ ! -L "$_bridge_link" ]; then
        printf '%s\n' "hermes-agent: $_bridge_link is not a managed symlink; remove it and re-apply" >&2
        exit 1
      fi
      mkdir -p "$(dirname "$_bridge_link")"
      ln -sfn "$_bridge_source" "$_bridge_link"
    ''
  );

  # WHY: the upstream plist hardcodes the log paths and offers no override, so
  # symlinks from the nucleus log directory make `nucleus-svc logs` find them.
  home.activation.symlinkHermesLogs = lib.mkIf pkgs.stdenv.hostPlatform.isDarwin (
    lib.hm.dag.entryAfter [ "linkGeneration" ] ''
      _hermes_log_dir="${config.home.homeDirectory}/Library/Application Support/nucleus/logs/hermes-agent"
      mkdir -p "$_hermes_log_dir"
      chown "${config.home.username}" "$_hermes_log_dir"
      for _f in "${config.home.homeDirectory}/Library/Logs/hermes-agent.log" \
                "${config.home.homeDirectory}/Library/Logs/hermes-agent.err.log"; do
        if [ -f "$_f" ] && [ ! -L "$_hermes_log_dir/$(basename "$_f")" ]; then
          ln -s "$_f" "$_hermes_log_dir/$(basename "$_f")"
        fi
      done
    ''
  );

  # Playwright browsers come from pkgs.playwright-driver.browsers in core.nix.
  # Windows has no store, so Sync-HermesConfig uses the bun.playwright pin.
}
