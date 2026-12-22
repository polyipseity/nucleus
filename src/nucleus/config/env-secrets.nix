# src/nucleus/config/env-secrets.nix: Centralized environment variable secrets catalog.
#
# Callers MUST pass `username`. Do NOT add a fallback chain (no default null,
# no config.home.username fallback, no getEnv "USER" fallback). Every caller
# has `username` via specialArgs or a local binding.
#
# Each catalog entry uses `values = { default?, MacBook?, NixOS?, Windows? }`:
# `default` applies to any host not keyed, and a host with neither a key nor
# `default` is not applicable.
{
  pkgs,
  lib,
  # WHY: default to the repo root relative to this file (src/nucleus/config →
  # ../../..).  env-secrets.nix is imported as a plain function (not a module),
  # so it does not receive specialArgs.  Callers that have repoRoot available
  # (modules threaded via specialArgs) pass it explicitly; the default keeps
  # standalone/test callers hermetic without threading the arg everywhere.
  # Matches the internal repoRoot = ../../..; used for ../users/registry.nix below.
  username,
  hostName,
  ...
}:
let
  managedPaths = import ./managed-paths.nix { inherit pkgs; };
  toolchainLinks = import ./toolchain-links.nix { inherit lib pkgs; };
  # Stable SYSTEM-root toolchain directories. The POSIX toolchain values below
  # point into these instead of raw store paths; see toolchain-links.nix for why.
  macLinkDir = toolchainLinks.linkDirFor "MacBook";
  nixosLinkDir = toolchainLinks.linkDirFor "NixOS";

  allUsers = import ../users/registry.nix {
    lib = pkgs.lib;
    repoRoot = ../../..;
    inherit hostName;
  };
  effectiveUsername = username;
  effectiveUser =
    if builtins.hasAttr effectiveUsername allUsers then allUsers.${effectiveUsername} else { };

  resolvedHomeDirectory =
    if hostName == "MacBook" then "/Users/${effectiveUsername}" else "/home/${effectiveUsername}";

  passwordStorePathRaw =
    if
      effectiveUser ? passwordStore
      && effectiveUser.passwordStore ? path
      && effectiveUser.passwordStore.path != ""
    then
      effectiveUser.passwordStore.path
    else
      "~/.password-store";

  passwordStoreDir = builtins.replaceStrings [ "~" ] [ resolvedHomeDirectory ] passwordStorePathRaw;

  passwordStoreDirWindows =
    let
      withProfile =
        builtins.replaceStrings [ "~/" "~" ] [ "%USERPROFILE%\\" "%USERPROFILE%" ]
          passwordStorePathRaw;
    in
    builtins.replaceStrings [ "/" ] [ "\\" ] withProfile;

  servicesJSON = builtins.fromJSON (builtins.readFile ../../nucleus_svc/services.json);
  litellmEndpoint = servicesJSON.litellm.network.default;
  ollamaHost = "${litellmEndpoint.host}:${toString litellmEndpoint.port}";

  # Each entry:
  #   values:  attrset { default?, MacBook?, NixOS?, Windows? }
  #   why:     inline justification
  #   userSpecific: true if the value depends on the logged-in user (default false)
  catalog = {
    CC = {
      values = {
        MacBook = "${macLinkDir}/clang/bin/clang";
        NixOS = "${nixosLinkDir}/clang/bin/clang";
        Windows = "clang";
      };
      why = "Nix CC for native builds \u2014 all-process on all hosts. On Windows, resolved from PATH by Machine-scope DSC.";
    };
    CXX = {
      values = {
        MacBook = "${macLinkDir}/clang/bin/clang++";
        NixOS = "${nixosLinkDir}/clang/bin/clang++";
        Windows = "clang++";
      };
      why = "Nix CXX for native builds \u2014 all-process on all hosts. On Windows, resolved from PATH by Machine-scope DSC.";
    };
    LD = {
      values = {
        MacBook = "${macLinkDir}/lld/bin/ld.lld";
        NixOS = "${nixosLinkDir}/lld/bin/ld.lld";
        Windows = "ld.lld";
      };
      why = "Nix LD for native builds \u2014 all-process on all hosts. On Windows, resolved from PATH by Machine-scope DSC.";
    };

    CMAKE_C_COMPILER_LAUNCHER = {
      values = {
        MacBook = "${macLinkDir}/sccache/bin/sccache";
        NixOS = "${nixosLinkDir}/sccache/bin/sccache";
        Windows = "sccache";
      };
      why = "Wrap CMake C compilation through sccache for cross-host C/C++ compiler caching. On Windows, resolved from PATH via Machine-scope DSC.";
    };
    CMAKE_CXX_COMPILER_LAUNCHER = {
      values = {
        MacBook = "${macLinkDir}/sccache/bin/sccache";
        NixOS = "${nixosLinkDir}/sccache/bin/sccache";
        Windows = "sccache";
      };
      why = "Wrap CMake C++ compilation through sccache for cross-host C/C++ compiler caching. On Windows, resolved from PATH via Machine-scope DSC.";
    };
    SCCACHE_CACHE_SIZE = {
      values = {
        default = "10000000000";
        Windows = "10000000000";
      };
      why = "10 GB sccache cache cap across all hosts. Value is exactly 10 * 10^9 bytes (10 GB). On Windows, set via Machine-scope DSC.";
    };
    SCCACHE_IDLE_TIMEOUT = {
      values = {
        default = "600";
        Windows = "600";
      };
      why = "sccache server idle timeout: 10 minutes. Server auto-exits after this idle period. On Windows, set via Machine-scope DSC.";
    };
    SCCACHE_IGNORE_SERVER_IO_ERROR = {
      values = {
        default = "0";
        Windows = "0";
      };
      why = "Hard-fail on sccache server I/O errors (default). Explicitly set to 0 to ensure builds fail fast when sccache is broken, preventing silent cache misses.";
    };
    SCCACHE_BASEDIRS = {
      values = {
        default = "/Users/${username}";
        NixOS = "/home/${username}";
        Windows = "%USERPROFILE%";
      };
      userSpecific = true;
      why = "Normalise home-directory prefix in sccache cache keys so the same project checked out under different parent paths produces cache hits. Set per-user because the value depends on the logged-in user's home directory.";
    };

    NEXTEST_TEST_THREADS = {
      values = {
        default = "4";
        Windows = "4";
      };
      why = "Limit cargo-nextest test runner concurrency to 4 parallel test threads across all hosts. Set all-process (not just shell) so IDE/debugger integrations also respect the cap.";
    };

    DEVELOPER_DIR = {
      values = {
        MacBook = "${macLinkDir}/apple-sdk";
      };
      why = "Enhanced apple-sdk with real tool symlinks, so xcrun resolves python3, git, make, etc. without Xcode CLT.";
    };
    SDKROOT = {
      values = {
        MacBook = "${macLinkDir}/apple-sdk/Platforms/MacOSX.platform/Developer/SDKs/MacOSX.sdk";
      };
      why = "Explicit SDKROOT avoids second xcrun invocation when DEVELOPER_DIR is set.";
    };
    LIBRARY_PATH = {
      values = {
        MacBook = "${macLinkDir}/libiconv/lib";
      };
      why = "Rustup-managed cargo on macOS needs libiconv in LIBRARY_PATH for crates with C deps.";
    };
    NIX_SSL_CERT_FILE = {
      values = {
        MacBook = "${macLinkDir}/cacert/etc/ssl/certs/ca-bundle.crt";
        NixOS = "${nixosLinkDir}/cacert/etc/ssl/certs/ca-bundle.crt";
        Windows = null;
      };
      why = "Nix-managed SSL cert bundle for all processes outside nix-daemon build environments. On NixOS, nix-daemon sets this for its own builds but GUI/CLI tools outside systemd also need it. Not applicable on Windows (no Nix store).";
    };

    EDITOR = {
      values = {
        MacBook = "nvim";
        NixOS = null;
        Windows = "nvim";
      };
      why = "Set by programs.neovim.defaultEditor on macOS (nvim activated) and NixOS. Windows Machine-scope DSC sets nvim for all-process parity.";
    };
    VISUAL = {
      values = {
        MacBook = "nvim";
        NixOS = null;
        Windows = "nvim";
      };
      why = "Set by programs.neovim.defaultEditor on macOS (nvim activated) and NixOS. Windows Machine-scope DSC sets nvim for all-process parity.";
    };

    OPENCODE_DISABLE_AUTOUPDATE = {
      values = {
        default = "true";
      };
      why = "Managed environment pins OpenCode; auto-updates introduce version skew. Now set on Windows too via Machine-scope DSC.";
    };

    OLLAMA_HOST = {
      values = {
        default = ollamaHost;
      };
      why = "Point CLI clients at LiteLLM proxy (127.0.0.1:4000) on all OSes instead of Ollama directly.";
    };

    REDIS_HOST = {
      values = {
        default = "127.0.0.1";
      };
      why = "LiteLLM Redis coordination + response cache endpoint. Shared across all hosts (localhost-only).";
    };
    REDIS_PORT = {
      values = {
        default = "6379";
      };
      why = "LiteLLM Redis coordination + response cache endpoint. Shared across all hosts.";
    };
    REDIS_USERNAME = {
      values = {
        default = "litellm";
      };
      why = "Redis ACL username for LiteLLM proxy. Non-secret; set on all hosts.";
    };

    OLLAMA_FLASH_ATTENTION = {
      values = {
        default = "1";
      };
      why = "Enable flash attention to reduce attention memory overhead on all hosts.";
    };
    OLLAMA_CONTEXT_LENGTH = {
      values = {
        default = "32000";
      };
      why = "Set 32k token context window for local Ollama models, matching the LiteLLM and VS Code token-limit policy.";
    };
    OLLAMA_KV_CACHE_TYPE = {
      values = {
        default = "q4_0";
      };
      why = "Compress KV cache with 4-bit quantisation to halve RAM footprint on all hosts.";
    };

    PASSWORD_STORE_DIR = {
      values = {
        default = passwordStoreDir;
        Windows = passwordStoreDirWindows;
      };
      userSpecific = true;
      why = "pass/QtPass/gopass password store location from src/users/<username>/password-store.json. Windows uses literal %USERPROFILE% for User-scope DSC.";
    };
    GOPASS_CONFIG_COUNT = {
      values = {
        default = "1";
      };
      userSpecific = true;
      why = "gopass config override count for password store path.";
    };
    GOPASS_CONFIG_KEY_1 = {
      values = {
        default = "path";
      };
      userSpecific = true;
      why = "gopass config override key for password store path.";
    };
    GOPASS_CONFIG_VALUE_1 = {
      values = {
        default = passwordStoreDir;
        Windows = passwordStoreDirWindows;
      };
      userSpecific = true;
      why = "gopass config override value for password store path from src/users/<username>/password-store.json. Windows uses literal %USERPROFILE% for User-scope DSC.";
    };

    NUCLEUS_HOST = {
      values = {
        MacBook = "MacBook";
        NixOS = "NixOS";
        Windows = "Windows";
      };
      why = "Canonical host name for VM host-scoping and host-aware consumers. Windows set in system/env.dsc.yml at Machine scope.";
    };

    # Runtime PATH is the system default with managed dirs prepended and
    # appended around it. This entry is the append half; the prepend half lives
    # in guiEnvAgent and gui-env-path in macos.nix.
    PATH = {
      values = {
        MacBook = managedPaths.toShellAppendPath;
      };
      excludeFromAll = true;
      userSpecific = true;
      why = "Managed PATH (append portion) for macOS GUI apps. All managed dirs are appended to avoid shadowing system executables. Propagated via gui-env-path activation step (launchctl setenv + launchctl config user path) and the one-shot gui-env LaunchAgent at login.";
    };

    STARSHIP_CACHE = {
      values = {
        default = "${resolvedHomeDirectory}/.cache/starship";
        Windows = "%USERPROFILE%\\.cache\\starship";
      };
      userSpecific = true;
      why = "Starship computed-state cache directory. Windows uses literal %USERPROFILE%.";
    };
    STARSHIP_CONFIG = {
      values = {
        default = "${resolvedHomeDirectory}/.config/starship.toml";
        Windows = "%USERPROFILE%\\.config\\starship.toml";
      };
      userSpecific = true;
      why = "Starship config path. POSIX uses out-of-store symlink. Windows uses literal %USERPROFILE%.";
    };

    # nix-darwin exports the gpg-agent SSH socket to POSIX shells only (its
    # snippet in /etc/zshenv is sourced by zsh/bash/fish). PowerShell reads this
    # entry through the profile token, and the macOS GUI domain through
    # macBookAllVars -> gui-env.
    SSH_AUTH_SOCK = {
      values = {
        MacBook = "${resolvedHomeDirectory}/.gnupg/S.gpg-agent.ssh";
      };
      userSpecific = true;
      why = "gpg-agent SSH socket (macOS). Default gpgconf location, serving the SSH protocol because src/nucleus/posix/gnupg.nix sets enableSSHSupport.";
    };

    RIP_GRAVEYARD = {
      values = {
        MacBook = "${resolvedHomeDirectory}/Library/Application Support/nucleus/state/rip/graveyard";
        NixOS = "${resolvedHomeDirectory}/.local/share/nucleus/state/rip/graveyard";
        Windows = "%LOCALAPPDATA%\\nucleus\\state\\rip\\graveyard";
      };
      userSpecific = true;
      why = "rip moves deleted files here instead of removing them. Unset, rip keeps the graveyard under $TMPDIR (graveyard-<user>), so the undo window ends with the session. Managed so it lands in a nucleus root and survives.";
    };

    VAGRANT_HOME = {
      values = {
        MacBook = "${resolvedHomeDirectory}/Library/Application Support/nucleus/state/vagrant";
        NixOS = "${resolvedHomeDirectory}/.local/share/nucleus/state/vagrant";
        Windows = "%LOCALAPPDATA%\\nucleus\\state\\vagrant";
      };
      userSpecific = true;
      why = "Vagrant keeps downloaded boxes, data directories, and its plugin registry under this directory. Managed so those files land in a nucleus root instead of the home directory.";
    };

    HOME = {
      values = {
        Windows = "%USERPROFILE%";
      };
      userSpecific = true;
      why = "Cross-OS parity: Unix-heritage tools (git, ssh, curl) expect HOME. Windows doesn't set HOME by default.";
    };
    NIX_PATH = {
      values = {
        Windows = "nixpkgs=flake:nixpkgs";
      };
      why = "Cross-OS parity: nixpkgs flake lookup via <nixpkgs> in Nix expressions.";
    };

    NLTK_DATA = {
      values = {
        MacBook = "${resolvedHomeDirectory}/Library/Application Support/nucleus/corpora/nltk";
        NixOS = "${resolvedHomeDirectory}/.local/share/nucleus/corpora/nltk";
        Windows = "%LOCALAPPDATA%\\nucleus\\corpora\\nltk";
      };
      userSpecific = true;
      why = "Apply-time cmudict corpus lives under the per-user nucleus root; NLTK's default ~/nltk_data is not srt-writable, and its proxied fetch times out here even though curl succeeds. No default value: the managed directory is asserted explicitly.";
    };

    NLTK_ALLOW_PROXIED_URLOPEN = {
      values = {
        default = "1";
      };
      why = "Documented fallback for NLTK's proxied fetch; that fetch times out on this host even though curl succeeds, so apply provisions cmudict instead of downloading at runtime. The default ~/nltk_data path is not srt-writable.";
    };

    QMD_CONFIG_DIR = {
      values = {
        MacBook = "${resolvedHomeDirectory}/Library/Application Support/nucleus/config/qmd";
        NixOS = "${resolvedHomeDirectory}/.local/share/nucleus/config/qmd";
        Windows = "%LOCALAPPDATA%\\nucleus\\config\\qmd";
      };
      userSpecific = true;
      why = "Keep qmd collections in the managed config root. A fresh config has no models block, so the pinned env paths below win over a stale ~/.config/qmd/index.yml.";
    };

    QMD_EMBED_MODEL = {
      values = {
        MacBook = "${resolvedHomeDirectory}/Library/Application Support/nucleus/models/qmd/embeddinggemma-300M-Q8_0.gguf";
        NixOS = "${resolvedHomeDirectory}/.local/share/nucleus/models/qmd/embeddinggemma-300M-Q8_0.gguf";
        Windows = "%LOCALAPPDATA%\\nucleus\\models\\qmd\\embeddinggemma-300M-Q8_0.gguf";
      };
      userSpecific = true;
      why = "Point qmd at the Nix-verified GGUF copy instead of downloading a model at first use.";
    };

    QMD_GENERATE_MODEL = {
      values = {
        MacBook = "${resolvedHomeDirectory}/Library/Application Support/nucleus/models/qmd/qmd-query-expansion-1.7B-q4_k_m.gguf";
        NixOS = "${resolvedHomeDirectory}/.local/share/nucleus/models/qmd/qmd-query-expansion-1.7B-q4_k_m.gguf";
        Windows = "%LOCALAPPDATA%\\nucleus\\models\\qmd\\qmd-query-expansion-1.7B-q4_k_m.gguf";
      };
      userSpecific = true;
      why = "Point qmd at the Nix-verified query-expansion GGUF instead of downloading a model at first use.";
    };

    QMD_RERANK_MODEL = {
      values = {
        MacBook = "${resolvedHomeDirectory}/Library/Application Support/nucleus/models/qmd/qwen3-reranker-0.6b-q8_0.gguf";
        NixOS = "${resolvedHomeDirectory}/.local/share/nucleus/models/qmd/qwen3-reranker-0.6b-q8_0.gguf";
        Windows = "%LOCALAPPDATA%\\nucleus\\models\\qmd\\qwen3-reranker-0.6b-q8_0.gguf";
      };
      userSpecific = true;
      why = "Point qmd at the Nix-verified reranker GGUF instead of downloading a model at first use.";
    };

    INDEX_PATH = {
      values = {
        MacBook = "${resolvedHomeDirectory}/Library/Application Support/nucleus/state/qmd/index.sqlite";
        NixOS = "${resolvedHomeDirectory}/.local/share/nucleus/state/qmd/index.sqlite";
        Windows = "%LOCALAPPDATA%\\nucleus\\state\\qmd\\index.sqlite";
      };
      userSpecific = true;
      why = "qmd resolves its SQLite index from INDEX_PATH before XDG_CACHE_HOME. The index is durable state, not a cache, so it belongs under the nucleus state root.";
    };

    PLAYWRIGHT_BROWSERS_PATH = {
      values = {
        MacBook = "${macLinkDir}/playwright-browsers";
        NixOS = "${nixosLinkDir}/playwright-browsers";
      };
      why = "Playwright browser binaries location. Resolves through the managed toolchain symlink to the Nix store path holding pre-built Chromium/Firefox/WebKit. System-wide so all tools (hermes-agent, agent-browser, opencode) can find browsers. On Windows, set by the hermes-config service.";
    };
  };

  # The host value, else `default`, else null when the host is not applicable.
  resolveValue =
    name: host:
    let
      entry = catalog.${name};
      userOverride =
        if effectiveUser ? envVars && effectiveUser.envVars ? ${name} then
          effectiveUser.envVars.${name}
        else
          null;
      hostValue =
        if entry.values ? ${host} then
          entry.values.${host}
        else if entry.values ? default then
          entry.values.default
        else
          null;
    in
    if userOverride != null then userOverride else hostValue;

  currentHost = hostName;

  filterAttrsByEntry =
    pred: host:
    builtins.listToAttrs (
      builtins.concatMap (
        name:
        let
          entry = catalog.${name};
        in
        if pred name entry then
          [
            {
              inherit name;
              value = resolveValue name host;
            }
          ]
        else
          [ ]
      ) (builtins.attrNames catalog)
    );

  # Every var for the current POSIX host except PATH, which activation and the
  # profile handle separately.
  allVars = filterAttrsByEntry (
    name: entry:
    (!entry ? excludeFromAll || !entry.excludeFromAll) && resolveValue name currentHost != null
  ) currentHost;

  # Non-user-specific vars for NixOS environment.variables.
  systemVars = filterAttrsByEntry (
    name: entry: (!entry ? userSpecific || !entry.userSpecific) && resolveValue name "NixOS" != null
  ) "NixOS";

  # Every MacBook var for the gui-env LaunchAgent, PATH excepted.
  macBookAllVars =
    let
      host = "MacBook";
      relevant = builtins.filter (
        name:
        let
          entry = catalog.${name};
        in
        (!entry ? excludeFromAll || !entry.excludeFromAll) && resolveValue name host != null
      ) (builtins.attrNames catalog);
    in
    builtins.concatStringsSep "\n" (
      builtins.map (
        name:
        let
          val = resolveValue name host;
        in
        if val != null then "/bin/launchctl setenv ${name} ${lib.strings.escapeShellArg val}" else ""
      ) relevant
    );

  # Read by the Windows parity tests.
  toJsonManifest = builtins.toJSON (
    builtins.map (
      name:
      let
        entry = catalog.${name};
      in
      {
        inherit name;
        userSpecific = entry ? userSpecific && entry.userSpecific;
        why = entry.why;
        hasNixOsEntry = entry.values ? NixOS || entry.values ? default;
        hasMacBookEntry = entry.values ? MacBook || entry.values ? default;
        hasWindowsEntry = entry.values ? Windows || entry.values ? default;
        nixosValue = resolveValue name "NixOS";
        macBookValue = resolveValue name "MacBook";
        windowsValue = resolveValue name "Windows";
      }
    ) (builtins.attrNames catalog)
  );

  getAllNixVarNames = builtins.attrNames catalog;
  # mkSecretArgs: build KEYFILE:ENVVAR pairs from the secrets catalog and sops config.
  # Usage: mkSecretArgs { inherit config secrets; }
  #   where config is the NixOS/darwin module config and secrets is from
  #   import ../../nucleus/environment/env-secrets.json (via builtins.fromJSON).
  mkSecretArgs =
    { config, secrets }:
    map (entry: "${config.sops.secrets.${entry.name}.path}:${entry.envVar}") secrets.secrets;

  # mkSecretArgsForConsumer: build KEYFILE:ENVVAR pairs filtered by consumer name.
  # Usage: mkSecretArgsForConsumer { inherit config secrets; consumer = "litellm"; }
  mkSecretArgsForConsumer =
    {
      config,
      secrets,
      consumer,
    }:
    let
      filtered = builtins.filter (entry: builtins.elem consumer entry.consumers) secrets.secrets;
    in
    map (entry: "${config.sops.secrets.${entry.name}.path}:${entry.envVar}") filtered;

in
{
  inherit
    catalog
    allVars
    systemVars
    macBookAllVars
    toJsonManifest
    getAllNixVarNames
    resolveValue
    passwordStoreDir
    currentHost
    mkSecretArgs
    mkSecretArgsForConsumer
    ;
}
