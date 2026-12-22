# tests/src/nucleus_integrations/apps-json-tests.nix: Structural invariant tests for app auto-start and menu-bar.
#
# Validates apps.json data integrity: host validity, autostart wiring,
# statusIcon structure, and scope invariants.
#
# Run with: nix-instantiate --eval --strict tests/src/nucleus_integrations/apps-json-tests.nix

let
  inherit (import ../../lib.nix)
    assert'
    all
    any
    ;

  appsJsonText = builtins.readFile ../../../src/nucleus_integrations/apps.json;

  parsedApps = builtins.fromJSON appsJsonText;
  appNames = builtins.filter (n: parsedApps.${n} ? hosts) (builtins.attrNames parsedApps);

  knownHosts = [
    "MacBook"
    "NixOS"
    "Windows"
  ];

  # Menu-bar apps expected to declare statusIcon on MacBook
  menuBarApps = [
    "Amphetamine"
    "Stats"
    "Mounty"
    "OrbStack"
    "MiddleClick"
    "Parsec"
    "Telegram"
    "WeChat"
    "WhatsApp"
    "Steam"
    "Discord"
    "Discord Canary"
    "BetterDisplay"
    "Rectangle"
    "LuLu"
    "Raycast"
    "AltTab"
    "LinearMouse"
    "battery"
  ];

  manualApps = [
    "MiddleClick"
    "Parsec"
  ];

  discordApps = [
    "Discord"
    "Discord Canary"
  ];
in
{
  tests = builtins.filter (x: x != null) [
    # === Structural: each app has at least one non-omitted host ===
    (assert' (all (
      name:
      let
        entry = parsedApps.${name};
        hosts = builtins.attrNames entry.hosts;
      in
      any (h: !(entry.hosts.${h} ? type) || entry.hosts.${h}.type != "omitted") hosts
    ) appNames) "Every app must have at least one non-omitted host")

    # === Structural: all host keys are valid ===
    (assert' (all (
      name:
      let
        entry = parsedApps.${name};
      in
      all (h: any (kh: kh == h) knownHosts) (builtins.attrNames entry.hosts)
    ) appNames) "All host keys must be MacBook, NixOS, or Windows")

    # === Omission rationale (negative) ===
    (assert' (all (
      name:
      let
        entry = parsedApps.${name};
        hosts = builtins.attrNames entry.hosts;
        forbidden = [
          "equivalent"
          "provides the"
          "covers"
          "uses the native"
          "native service"
          "WSL"
          "Docker Desktop"
          "PowerToys"
          "WinFsp"
        ];
        justificationForbidden =
          just: all (phrase: !(builtins.match ".*${phrase}.*" just != null)) forbidden;
      in
      all (
        h:
        let
          hostEntry = entry.hosts.${h};
        in
        if hostEntry ? type && hostEntry.type == "omitted" then
          justificationForbidden hostEntry.justification
        else
          true
      ) hosts
    ) appNames) "Omitted entries must not cite equivalent apps")

    # === autostartEnabled is required for launched kinds, forbidden for manual ===
    (assert' (all (
      name:
      let
        entry = parsedApps.${name};
        hosts = builtins.attrNames entry.hosts;
      in
      all (
        h:
        let
          hostEntry = entry.hosts.${h};
        in
        if hostEntry ? type && hostEntry.type == "omitted" then
          true
        else if hostEntry.kind == "manual" then
          !(hostEntry ? autostartEnabled)
        else
          hostEntry ? autostartEnabled
      ) hosts
    ) appNames) "autostartEnabled is required except on manual entries")

    # === macos-system-extension entries must declare bundleId + approvalInstructions ===
    (assert' (all (
      name:
      let
        entry = parsedApps.${name};
        hosts = builtins.attrNames entry.hosts;
      in
      all (
        h:
        let
          hostEntry = entry.hosts.${h};
        in
        if
          hostEntry ? kind && hostEntry.kind == "macos-system-extension" && hostEntry.platform == "macOS"
        then
          hostEntry ? bundleId
          && hostEntry.bundleId != ""
          && hostEntry ? approvalInstructions
          && hostEntry.approvalInstructions != ""
        else
          true
      ) hosts
    ) appNames) "macos-system-extension entries must have bundleId + approvalInstructions")

    # === Platform coherence: a platform-prefixed kind must match its host platform ===
    (assert' (all (
      name:
      let
        entry = parsedApps.${name};
        hosts = builtins.attrNames entry.hosts;
      in
      all (
        h:
        let
          hostEntry = entry.hosts.${h};
          kind = hostEntry.kind or "";
          expected =
            if builtins.match "macos-.*" kind != null then
              "macOS"
            else if builtins.match "nixos-.*" kind != null then
              "NixOS"
            else if builtins.match "windows-.*" kind != null then
              "Windows"
            else
              null;
        in
        if expected == null then true else hostEntry.platform == expected
      ) hosts
    ) appNames) "A platform-prefixed autostart kind must match its host platform")

    # === Platform coherence: a platform-prefixed statusIcon kind must match its host ===
    (assert' (all (
      name:
      let
        entry = parsedApps.${name};
        hosts = builtins.attrNames entry.hosts;
      in
      all (
        h:
        let
          hostEntry = entry.hosts.${h};
        in
        if !(hostEntry ? statusIcon) then
          true
        else
          let
            kind = hostEntry.statusIcon.kind or "";
            expected =
              if builtins.match "macos-.*" kind != null then
                "macOS"
              else if builtins.match "nixos-.*" kind != null then
                "NixOS"
              else if builtins.match "windows-.*" kind != null then
                "Windows"
              else
                null;
          in
          if expected == null then true else hostEntry.platform == expected
      ) hosts
    ) appNames) "A platform-prefixed statusIcon kind must match its host platform")

    # === Kinds no script can converge must carry approvalInstructions ===
    (assert' (all (
      name:
      let
        entry = parsedApps.${name};
        hosts = builtins.attrNames entry.hosts;
      in
      all (
        h:
        let
          hostEntry = entry.hosts.${h};
          kind = hostEntry.kind or "";
        in
        if kind == "macos-system-extension" || kind == "manual" then
          hostEntry ? approvalInstructions && hostEntry.approvalInstructions != ""
        else
          true
      ) hosts
    ) appNames) "macos-system-extension and manual entries must have approvalInstructions")

    # === Per-app approval instructions ===
    (assert' (
      builtins.match ".*Accessibility.*" (
        parsedApps."Chrome Remote Desktop Host".hosts.MacBook.approvalInstructions or ""
      ) != null
    ) "Chrome Remote Desktop Host: Accessibility approval instructions")

    # === Menu-bar: apps with controllable tray icons must declare statusIcon ===
    (assert' (all (
      name: parsedApps.${name}.hosts.MacBook ? statusIcon
    ) menuBarApps) "Every app with a controllable tray icon must declare statusIcon on MacBook")

    # === Menu-bar: manual entries ===
    (assert' (all (
      name:
      let
        macbookHost = parsedApps.${name}.hosts.MacBook;
      in
      macbookHost.statusIcon.kind == "manual"
    ) manualApps) "Manual apps must have statusIcon.kind=manual")

    # === Menu-bar: Discord apps converge a key in their own JSON settings file ===
    # WHY pinned: the tray has no readable preference domain, so the declaration
    # names the file and the key. A host that falls back to a mechanism nobody
    # writes would report converged while the icon never changes.
    (assert' (all (
      name:
      let
        hosts = parsedApps.${name}.hosts;
        shared =
          h:
          let
            icon = hosts.${h}.statusIcon;
          in
          icon.kind == "json-file-key"
          && icon.key == "systemTray"
          && icon.iconVisible == false
          && icon.iconVisibleValue == true
          && icon.iconHiddenValue == false;
      in
      shared "MacBook" && shared "NixOS" && shared "Windows"
    ) discordApps) "Discord apps must use json-file-key for tray convergence")

    # === Menu-bar: each Discord build reads its own settings file ===
    (assert' (
      parsedApps."Discord".hosts.MacBook.statusIcon.jsonPath
      != parsedApps."Discord Canary".hosts.MacBook.statusIcon.jsonPath
      &&
        parsedApps."Discord".hosts.Windows.statusIcon.jsonPath
        != parsedApps."Discord Canary".hosts.Windows.statusIcon.jsonPath
    ) "Discord and Discord Canary must read different settings files")
  ];

  success = true;
  message = "Apps.json structural tests passed";
}
