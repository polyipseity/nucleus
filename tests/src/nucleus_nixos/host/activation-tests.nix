# tests/src/nucleus_nixos/host/activation-tests.nix: NixOS system activation
# resets the SYSTEM health store as root after root symlink setup.
#
# Run with:
#   nix-instantiate --eval --strict tests/src/nucleus_nixos/host/activation-tests.nix
let
  inherit (import ../../../lib.nix) assert';

  lib = import <nixpkgs/lib>;
  nucleusPath = "/nix/store/nucleus";
  username = "testuser";

  evaluated = import ../../../../src/nucleus_nixos/host/activation.nix {
    config = {
      nucleus.logging = {
        logDir = "/home/testuser/.local/share/nucleus/logs";
        rotation.expiry = "14d";
        systemLogDir = "/var/lib/nucleus/logs";
      };
      modules.gc = {
        expiry = "14d";
        generationsKeep = 3;
        nixStoreExpiry = "14d";
        systemGenerationsKeep = 3;
      };
      users.users.${username} = {
        home = "/home/testuser";
        group = "users";
      };
      home-manager.users.${username}.home.profileDirectory = "/home/testuser/.nix-profile";
    };
    inherit lib;
    pkgs = {
      writeText = name: _text: "/nix/store/${name}";
    };
    inherit username;
    nucleusApps = {
      nucleus = nucleusPath;
    };
  };

  activationScripts = evaluated.system.activationScripts;
  reset = activationScripts.nixosResetServiceHealth;
  resetBody = reset.content or reset;
  systemdServices = evaluated.systemd.services;
  systemdUserServices = evaluated.systemd.user.services;
  gcExecStarts = map (name: systemdServices.${name}.serviceConfig.ExecStart) [
    "nucleus-log-gc-system"
    "nucleus-nix-store-gc"
    "nucleus-gc-weekly"
  ];
  gcExpectedExecStarts = [
    "${nucleusPath}/bin/nucleus logs gc --scope system"
    "${nucleusPath}/bin/nucleus gc nix-store"
    "${nucleusPath}/bin/nucleus gc --no-system-gc --no-nix-gc --no-log-gc --no-sccache-gc"
  ];
  gcWeeklyFlags = lib.splitString " " systemdServices."nucleus-gc-weekly".serviceConfig.ExecStart;
  gcWeeklyEnvironment = systemdServices."nucleus-gc-weekly".serviceConfig.Environment;
  systemdTimers = evaluated.systemd.timers;
  gcPipelineServices = builtins.filter (
    name:
    let
      exec = systemdServices.${name}.serviceConfig.ExecStart or "";
    in
    lib.hasPrefix "${nucleusPath}/bin/nucleus gc" exec && !(lib.hasInfix " gc nix-store" exec)
  ) (builtins.attrNames systemdServices);
  gcEnvironments = map (name: systemdServices.${name}.serviceConfig.Environment) [
    "nucleus-log-gc-system"
    "nucleus-nix-store-gc"
    "nucleus-gc-weekly"
  ];
  gcUserExecStart = systemdUserServices."nucleus-log-gc-user".serviceConfig.ExecStart;
  gcUserEnvironment = systemdUserServices."nucleus-log-gc-user".serviceConfig.Environment;
  bodyTexts = builtins.map (
    name:
    let
      value = activationScripts.${name};
    in
    if builtins.isAttrs value then value.content or value.text or "" else value
  ) (builtins.attrNames activationScripts);
  allText = builtins.concatStringsSep "\n" bodyTexts;
  systemParts = lib.splitString "svc reset-health --system" allText;

  tests = [
    (assert' (lib.hasInfix "\"${nucleusPath}/bin/nucleus\" svc reset-health --system" resetBody) "NixOS activation must reset the SYSTEM health store")
    (assert' (lib.hasInfix "NUCLEUS_NONINTERACTIVE=1 \"${nucleusPath}/bin/nucleus\" svc reset-health --system" resetBody) "NixOS reset activation must mark strict mode")
    (assert' (lib.hasInfix "NUCLEUS_NONINTERACTIVE=1 \"${nucleusPath}/bin/nucleus\" apply internal nixosLaunchNvim" allText) "NixOS launch-nvim activation must mark strict mode")
    (assert' (lib.hasInfix "NUCLEUS_NONINTERACTIVE=1 \"${nucleusPath}/bin/nucleus\" apply internal nixosNucleusRootSymlinks" allText) "NixOS root-symlink activation must mark strict mode")
    (assert' (lib.hasInfix "NUCLEUS_NONINTERACTIVE=1 \"${nucleusPath}/bin/nucleus\" apply internal nixosEnsureLogDirs" allText) "NixOS log-dir activation must mark strict mode")
    (assert' (lib.hasInfix "NUCLEUS_NONINTERACTIVE=1 \"${nucleusPath}/bin/nucleus\" apply internal nixosVerifyNucleusServices" allText) "NixOS verify activation must mark strict mode")
    (assert' (
      (systemdServices."nucleus-service-watchdog".environment.NUCLEUS_NONINTERACTIVE or "") == "1"
    ) "NixOS system watchdog environment must mark strict mode")
    (assert' (
      (systemdUserServices."nucleus-service-watchdog-user".environment.NUCLEUS_NONINTERACTIVE or "")
      == "1"
    ) "NixOS user watchdog environment must mark strict mode")
    (assert' (
      systemdTimers."nucleus-nix-store-gc".timerConfig.OnCalendar == "12:00:00"
    ) "NixOS store GC timer must run daily")
    (assert' (
      systemdTimers."nucleus-gc-weekly".timerConfig.OnCalendar == "Sun *-*-* 12:00:00"
    ) "NixOS weekly GC timer name must match a seven-day interval")
    (assert' (builtins.all (flag: builtins.elem flag gcWeeklyFlags) [
      "--no-system-gc"
      "--no-nix-gc"
      "--no-log-gc"
      "--no-sccache-gc"
    ]) "NixOS weekly GC must disable every step owned by the daily jobs")
    (assert' (builtins.all (
      name:
      builtins.elem "--no-nix-gc" (lib.splitString " " systemdServices.${name}.serviceConfig.ExecStart)
    ) gcPipelineServices) "no NixOS scheduled gc pipeline may collect the store a second time")
    (assert' (
      gcExecStarts == gcExpectedExecStarts
      && builtins.all (value: !(lib.hasInfix "/usr/bin/env" value)) gcExecStarts
    ) "NixOS scheduled GC ExecStart commands must be plain nucleus commands")
    (assert' (
      gcUserExecStart == "${nucleusPath}/bin/nucleus logs gc --scope user"
      && !(lib.hasInfix "/usr/bin/env" gcUserExecStart)
    ) "NixOS user log GC ExecStart must be a plain nucleus command")
    (assert' (builtins.all (
      values: builtins.elem "NUCLEUS_NONINTERACTIVE=1" values
    ) gcEnvironments) "NixOS scheduled GC unit environments must mark strict mode")
    (assert' (builtins.elem "NUCLEUS_NONINTERACTIVE=1" gcUserEnvironment) "NixOS user log GC unit environment must mark strict mode")
    (assert' (
      !(builtins.any (value: lib.hasPrefix "NUCLEUS_LOG_EXPIRY=" value) gcWeeklyEnvironment)
    ) "NixOS weekly GC must not pass the disabled log expiry")
    (assert' (
      builtins.length systemParts == 2
    ) "NixOS system activation must call svc reset-health --system once")
    (assert' (
      !(lib.hasInfix "reset-health --user" allText)
    ) "NixOS system activation must not reset the USER health store")
    (assert' (
      reset._type or "" == "order" && (reset.priority or 0) == 1500
    ) "nixosResetServiceHealth must use lib.mkAfter")
    (assert' (
      (activationScripts.nixosNucleusRootSymlinks._type or "") == "order"
    ) "NixOS root symlink setup must remain an ordered activation script")
  ];
in
builtins.seq (builtins.deepSeq tests null) {
  success = true;
  testCount = builtins.length tests;
  message = "NixOS activation tests passed";
}
