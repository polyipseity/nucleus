# tests/src/nucleus_gc/scheduled-strict-env-tests.nix: scheduled and service
# manager units carry the strict environment marker and plain nucleus commands.
#
# The units are evaluated from their modules, so a marker or command change is
# read from the real unit definitions rather than matched as source text.
#
# Run with:
#   nix-instantiate --eval --strict tests/src/nucleus_gc/scheduled-strict-env-tests.nix
let
  inherit (import ../../lib.nix) assert';

  lib = import <nixpkgs/lib>;

  fakePkg = "/nix/store/fake";

  nucleusPath = "/nix/store/nucleus";
  nucleusApps = {
    nucleus = nucleusPath;
  };

  mkPkgs =
    {
      isDarwin,
      isLinux,
    }:
    {
      inherit lib;
      stdenv.hostPlatform = {
        inherit
          isDarwin
          isLinux
          ;
      };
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

  macPkgs = mkPkgs {
    isDarwin = true;
    isLinux = false;
  };
  nixosPkgs = mkPkgs {
    isDarwin = false;
    isLinux = true;
  };

  secrets = builtins.fromJSON (builtins.readFile ../../../src/nucleus/environment/env-secrets.json);
  sopsSecrets = builtins.listToAttrs (
    map (secret: {
      name = secret.name;
      value = {
        path = "/run/secrets/${secret.name}";
      };
    }) secrets.secrets
  );

  macConfig = {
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

  nixosConfig = {
    home = {
      username = "testuser";
      homeDirectory = "/home/testuser";
      profileDirectory = "/home/testuser/.nix-profile";
    };
    nucleus.logging = {
      logDir = "/home/testuser/.local/share/nucleus/logs";
      systemLogDir = "/var/lib/nucleus/logs";
    };
    users.users.testuser = {
      home = "/home/testuser";
    };
    sops.secrets = sopsSecrets;
  };

  macCamillaConfig = macConfig // {
    home-manager.users.testuser.nucleus.logging.logDir =
      "/Users/testuser/Library/Application Support/nucleus/logs";
  };

  plainArgs = args: builtins.all (arg: !(lib.hasInfix "/usr/bin/env" arg)) args;
  plainCommand = command: !(lib.hasInfix "/usr/bin/env" command);

  # 1. src/nucleus/posix/base.nix launchd daemons.
  posixEvaluated = lib.evalModules {
    specialArgs = {
      pkgs = macPkgs;
      inherit nucleusApps;
      hostName = "MacBook";
      repoRoot = "/repo";
      username = "testuser";
    };
    modules = [
      (import ../../../src/nucleus/posix/base.nix)
      {
        options.launchd.daemons = lib.mkOption {
          type = lib.types.attrsOf lib.types.anything;
          default = { };
        };
        options.system.activationScripts = lib.mkOption {
          type = lib.types.attrsOf lib.types.anything;
          default = { };
        };
        options.nix.settings = lib.mkOption {
          type = lib.types.attrsOf lib.types.anything;
          default = { };
        };
        options.programs.zsh.enable = lib.mkOption {
          type = lib.types.bool;
          default = false;
        };
        options.nucleus.logging.rotation.expiry = lib.mkOption {
          type = lib.types.str;
          default = "14d";
        };
      }
    ];
  };
  posixDaemons = posixEvaluated.config.launchd.daemons;
  posixExpectedNames = builtins.sort builtins.lessThan [
    "gc-weekly"
    "log-gc-system"
    "nixStoreGc"
    "nixStoreOptimise"
  ];
  posixNucleusNames = builtins.sort builtins.lessThan [
    "gc-weekly"
    "log-gc-system"
    "nixStoreGc"
  ];
  posixDaemonConfigs = map (name: posixDaemons.${name}.serviceConfig) posixNucleusNames;
  posixGcWeekly = posixDaemons.gc-weekly.serviceConfig;
  posixStoreGc = posixDaemons.nixStoreGc.serviceConfig;
  gcCommands = import ../../../src/nucleus_gc/gc-activations.nix { inherit nucleusApps; };
  posixPipelineCommands =
    builtins.filter
      (
        command:
        lib.hasPrefix "exec ${nucleusPath}/bin/nucleus gc" command
        && !(lib.hasInfix " gc nix-store" command)
      )
      (
        map (name: builtins.elemAt posixDaemons.${name}.serviceConfig.ProgramArguments 2) posixNucleusNames
      );

  # 2. src/nucleus_macos/platform/launchd-agents.nix launchd agents.
  launchdAgents = import ../../../src/nucleus_macos/platform/launchd-agents.nix {
    config = macConfig;
    lib = lib;
    pkgs = macPkgs;
    username = "testuser";
    inherit nucleusApps;
    hostName = "MacBook";
  };
  agentNames = builtins.sort builtins.lessThan [
    "betterdisplay-heartbeat"
    "ds-store-gc"
    "gui-env"
    "hermes-backup-full"
    "hermes-backup-quick"
    "icloud-exclusions"
    "log-gc-user"
    "nix-index-update"
    "sccache-gc"
    "service-watchdog-user"
    "spotlight-exclusions"
  ];
  agentConfigs = map (name: launchdAgents.launchd.agents.${name}.config) agentNames;

  # 3. src/nucleus_macos/host/service-watchdog.nix daemon.
  watchdog = import ../../../src/nucleus_macos/host/service-watchdog.nix {
    config = macConfig;
    lib = lib;
    pkgs = macPkgs;
    inherit nucleusApps;
    username = "testuser";
  };
  watchdogConfig = watchdog.launchd.daemons."service-watchdog".serviceConfig;

  # 5. src/nucleus_nixos/platform/default.nix systemd user services.
  hmLib = lib // {
    hm = {
      dag.entryAfter = after: body: {
        inherit after body;
      };
      gvariant = {
        mkTuple = values: values;
        mkUint32 = value: value;
      };
    };
  };
  nixosPlatformEvaluated = lib.evalModules {
    specialArgs = {
      lib = hmLib;
      pkgs = nixosPkgs;
      inherit nucleusApps;
    };
    modules = [
      (import ../../../src/nucleus_nixos/platform/default.nix)
      {
        options.dconf.enable = lib.mkOption {
          type = lib.types.bool;
          default = false;
        };
        options.dconf.settings = lib.mkOption {
          type = lib.types.attrsOf lib.types.anything;
          default = { };
        };
        options.home.activation = lib.mkOption {
          type = lib.types.attrsOf lib.types.anything;
          default = { };
        };
        options.home.homeDirectory = lib.mkOption {
          type = lib.types.str;
          default = "/home/testuser";
        };
        options.home.profileDirectory = lib.mkOption {
          type = lib.types.str;
          default = "/home/testuser/.nix-profile";
        };
        options.systemd.user.services = lib.mkOption {
          type = lib.types.attrsOf lib.types.anything;
          default = { };
        };
        options.systemd.user.timers = lib.mkOption {
          type = lib.types.attrsOf lib.types.anything;
          default = { };
        };
        options.xdg.mimeApps = lib.mkOption {
          type = lib.types.attrsOf lib.types.anything;
          default = { };
        };
      }
    ];
  };
  nixosUserServices = nixosPlatformEvaluated.config.systemd.user.services;
  nixosExpectedServices = builtins.sort builtins.lessThan [
    "hermes-backup-full"
    "hermes-backup-quick"
    "nix-index-update"
    "sccache-gc"
  ];

  # 6. src/nucleus_macos/host/ai.nix litellm daemon.
  macAi = import ../../../src/nucleus_macos/host/ai.nix {
    config = macConfig;
    lib = lib;
    pkgs = macPkgs;
    inherit nucleusApps;
    username = "testuser";
  };
  macLitellm = macAi.launchd.daemons.litellm.serviceConfig;

  # 7. src/nucleus_macos/host/camilladsp.nix daemons and agents.
  macCamilladsp = import ../../../src/nucleus_macos/host/camilladsp.nix {
    config = macCamillaConfig;
    lib = lib;
    pkgs = macPkgs;
    inherit nucleusApps;
    username = "testuser";
  };
  macCamilladspDaemon = macCamilladsp.launchd.daemons.camilladsp.serviceConfig;
  macCamilladspHeartbeat =
    macCamilladsp.home-manager.users.testuser.launchd.agents."camilladsp-heartbeat";

  # 8. src/nucleus_nixos/host/ai.nix litellm service.
  nixosAi = import ../../../src/nucleus_nixos/host/ai.nix {
    config = nixosConfig;
    lib = lib;
    pkgs = nixosPkgs;
    inherit nucleusApps;
    username = "testuser";
  };
  nixosLitellm = nixosAi.systemd.services.litellm;

  # 9. src/nucleus_nixos/host/camilladsp.nix system and user services.
  nixosCamilladsp = import ../../../src/nucleus_nixos/host/camilladsp.nix {
    lib = lib;
    inherit nucleusApps;
    username = "testuser";
  };
  nixosCamilladspDaemon = nixosCamilladsp.systemd.services.camilladsp;
  nixosCamilladspHeartbeat = nixosCamilladsp.systemd.user.services.camilladsp-heartbeat;

  tests = [
    # 1. posix launchd daemons.
    (assert' (
      builtins.attrNames posixDaemons == posixExpectedNames
    ) "posix base must define the scheduled GC launchd daemons")
    (assert' (builtins.all (
      cfg: cfg.EnvironmentVariables.NUCLEUS_NONINTERACTIVE == "1"
    ) posixDaemonConfigs) "posix launchd daemons must mark strict mode")
    (assert' (builtins.all (
      cfg: plainArgs cfg.ProgramArguments
    ) posixDaemonConfigs) "posix launchd daemon commands must not hardcode /usr/bin/env")
    (assert' (
      posixStoreGc.ProgramArguments == [
        "/bin/sh"
        "-c"
        "exec ${gcCommands.nixStoreGc}"
      ]
      &&
        posixStoreGc.StartCalendarInterval == [
          {
            Hour = 12;
            Minute = 0;
          }
        ]
    ) "posix nixStoreGc must run the shared store job daily at noon")
    (assert' (
      posixGcWeekly.ProgramArguments == [
        "/bin/sh"
        "-c"
        "exec ${gcCommands.gcWeekly}"
      ]
    ) "posix gc-weekly must run the shared weekly sweep command")
    (assert' (
      posixGcWeekly.StartInterval == 7 * 24 * 60 * 60
    ) "posix gc-weekly name must match a seven-day interval")
    (assert' (
      !(posixGcWeekly.EnvironmentVariables ? NUCLEUS_LOG_EXPIRY)
    ) "posix gc-weekly must not pass the disabled log expiry")
    (assert' (builtins.all (command: builtins.elem "--no-nix-gc" (lib.splitString " " command))
      posixPipelineCommands
    ) "posix scheduled gc pipelines must disable collecting the store a second time")

    # 2. macOS launchd agents.
    (assert' (
      builtins.attrNames launchdAgents.launchd.agents == agentNames
    ) "macOS launchd agents must match the expected agent set")
    (assert' (builtins.all (
      cfg: cfg.EnvironmentVariables.NUCLEUS_NONINTERACTIVE == "1"
    ) agentConfigs) "macOS launchd agents must mark strict mode")
    (assert' (builtins.all (
      cfg: plainArgs cfg.ProgramArguments
    ) agentConfigs) "macOS launchd agent commands must not hardcode /usr/bin/env")

    # 3. macOS service watchdog daemon.
    (assert' (
      watchdogConfig.EnvironmentVariables.NUCLEUS_NONINTERACTIVE == "1"
    ) "macOS watchdog daemon must mark strict mode")
    (assert' (plainArgs watchdogConfig.ProgramArguments) "macOS watchdog command must not hardcode /usr/bin/env")

    # 5. NixOS systemd user services.
    (assert' (
      builtins.attrNames nixosUserServices == nixosExpectedServices
    ) "NixOS platform must define the expected systemd user services")
    (assert' (builtins.all (
      name: builtins.elem "NUCLEUS_NONINTERACTIVE=1" nixosUserServices.${name}.Service.Environment
    ) nixosExpectedServices) "NixOS systemd user services must mark strict mode")
    (assert' (builtins.all (
      name: plainCommand nixosUserServices.${name}.Service.ExecStart
    ) nixosExpectedServices) "NixOS systemd user service commands must not hardcode /usr/bin/env")

    # 6. macOS litellm daemon.
    (assert' (
      macLitellm.EnvironmentVariables.NUCLEUS_NONINTERACTIVE == "1"
    ) "macOS litellm daemon must mark strict mode")
    (assert' (plainArgs macLitellm.ProgramArguments) "macOS litellm command must not hardcode /usr/bin/env")

    # 7. macOS camilladsp daemon and heartbeat agent.
    (assert' (
      macCamilladspDaemon.EnvironmentVariables.NUCLEUS_NONINTERACTIVE == "1"
    ) "macOS camilladsp daemon must mark strict mode")
    (assert' (plainArgs macCamilladspDaemon.ProgramArguments) "macOS camilladsp daemon command must not hardcode /usr/bin/env")
    (assert' (
      macCamilladspHeartbeat.config.EnvironmentVariables.NUCLEUS_NONINTERACTIVE == "1"
    ) "macOS camilladsp heartbeat agent must mark strict mode")
    (assert' (plainArgs macCamilladspHeartbeat.config.ProgramArguments) "macOS camilladsp heartbeat command must not hardcode /usr/bin/env")

    # 8. NixOS litellm service.
    (assert' (
      nixosLitellm.environment.NUCLEUS_NONINTERACTIVE == "1"
    ) "NixOS litellm service must mark strict mode")
    (assert' (plainCommand nixosLitellm.serviceConfig.ExecStart) "NixOS litellm service command must not hardcode /usr/bin/env")

    # 9. NixOS camilladsp system and user services.
    (assert' (
      nixosCamilladspDaemon.environment.NUCLEUS_NONINTERACTIVE == "1"
    ) "NixOS camilladsp system service must mark strict mode")
    (assert' (plainCommand nixosCamilladspDaemon.serviceConfig.ExecStart) "NixOS camilladsp system command must not hardcode /usr/bin/env")
    (assert' (
      nixosCamilladspHeartbeat.environment.NUCLEUS_NONINTERACTIVE == "1"
    ) "NixOS camilladsp heartbeat user service must mark strict mode")
    (assert' (plainCommand nixosCamilladspHeartbeat.serviceConfig.ExecStart) "NixOS camilladsp heartbeat command must not hardcode /usr/bin/env")
  ];
in
builtins.seq (builtins.deepSeq tests null) {
  success = true;
  testCount = builtins.length tests;
  message = "scheduled strict env tests passed";
}
