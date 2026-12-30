# src/nucleus_nixos/host/desktop.nix - Desktop, power management, and remote-access services.
# Both GNOME and KDE Plasma ship an archive manager (File Roller, Ark) and a
# terminal-opening context-menu action, so switching desktops loses neither.
# Power management lives here because desktop, remote access, and power posture
# all use the NixOS services layer.
{ lib, pkgs, ... }:

let
  # Bundle scripts into the nix store so activation reads them without
  # NUCLEUS_REPO_ROOT, like activation.nix. WHY pythonModules: the activation
  # steps import from the bundle's own src/ tree, so every package their import
  # closure reaches is copied; the list stays import-closed
  # (tests/test_package_registration.py).
  activationBundle = pkgs.callPackage ../../nucleus/config/script-tree.nix {
    pythonModules = [
      "nucleus"
      "nucleus_cloud"
      "nucleus_integrations"
      "nucleus_nixos"
      "nucleus_svc"
    ];
  };

  # WHY the store interpreter and bundle tree: activation keeps no checkout on
  # PATH, and the steps import nucleus_nixos rather than a shell script.
  # WHY escaping lives here: every argument is shell-escaped before joining, so
  # a call site passes a raw value and must never pre-escape it.
  nixosStep =
    module: args:
    "PYTHONPATH=${lib.escapeShellArg "${activationBundle}/src"} "
    + "${lib.escapeShellArg "${pkgs.python3}/bin/python"} -m nucleus_nixos "
    + lib.escapeShellArg module
    + lib.optionalString (args != [ ]) (" " + lib.concatStringsSep " " (map lib.escapeShellArg args));
in
{
  # vkms gives a software-only display when no monitor is attached, mirroring the
  # macOS BetterDisplay HeadlessDisplay.  It is a kernel-native virtual DRM
  # driver, adding a display alongside any real GPU rather than replacing it.
  boot.kernelModules = [ "vkms" ];

  # OBS comes from the cross-host registry (core/default.nix "obs-studio"), so only the
  # virtual-camera backend is pulled in here.  package = null avoids a second
  # wrapped install; enableVirtualCamera wires v4l2loopback and polkit on its own.
  programs.obs-studio.enable = true;
  programs.obs-studio.package = null;
  programs.obs-studio.enableVirtualCamera = true;

  services.xserver = {
    enable = true;
  };

  services.desktopManager.gnome.enable = true;
  services.desktopManager.plasma6.enable = true;

  # One display manager for both sessions.
  services.displayManager.gdm.enable = true;

  # fcitx5 is the input method framework, paired with kimpanel for GNOME
  # Wayland candidate-window positioning. The profile declares U.S. and
  # Cangjie 5, replacing the previous single xkb us input-source setup.
  i18n.inputMethod = {
    enable = true;
    type = "fcitx5";
    fcitx5 = {
      addons = [ pkgs.fcitx5-table-extra ];
      waylandFrontend = true;
      settings = {
        globalOptions = {
          Hotkey.EnumerateWithTriggerKeys = true;
          "Hotkey/TriggerKeys"."0" = "Control+space";
        };
        inputMethod = {
          "Groups/0" = {
            Name = "Default";
            "Default Layout" = "us";
            DefaultIM = "keyboard-us";
          };
          "Groups/0/Items/0".Name = "keyboard-us";
          "Groups/0/Items/1".Name = "cangjie5";
          GroupOrder."0" = "Default";
        };
      };
    };
  };

  # seahorse (GNOME) and ksshaskpass (Plasma) both set programs.ssh.askPassword;
  # pinning one implementation keeps full toplevel evaluation from failing on
  # conflicting values while both desktops are enabled.
  programs.ssh.askPassword = lib.mkForce "${pkgs.kdePackages.ksshaskpass}/bin/ksshaskpass";

  environment.systemPackages =
    (with pkgs; [
      file-roller
      gnomeExtensions.kimpanel
      kdePackages.ark

      # Terminal emulators for the "Open in Terminal" context menu action.
      gnome-terminal # default terminal for GNOME "Open in Terminal"
      kdePackages.konsole # default terminal for KDE "Open in Terminal"

      # Dynamic governor tuning by AC/battery state beats static CPU caps.
      auto-cpufreq

      # Outbound remote desktop.  Parsec covers low-latency GPU sessions;
      # Chrome Remote Desktop has no nixpkgs package, so MANUAL.md covers the
      # Debian install and the one-time browser authorization for inbound access
      # (X11 logins only).
      parsec-bin

      easyeffects # graphical PipeWire audio processing GUI

      # WHY: zenity draws the modal dialog the "strip metadata" Nautilus entry
      # uses to report inputs it could not process.
      zenity
    ])
    ++ lib.optionals (pkgs.gnome ? nautilus-open-terminal) [
      pkgs.gnome.nautilus-open-terminal # adds "Open in Terminal" to Files context menu when available
    ];

  # GNOME core apps.  NTFS mount policy lives in filesystems.nix.
  services.gnome.core-apps.enable = true;

  # auto-cpufreq is the managed power optimizer daemon.  GNOME may enable
  # power-profiles-daemon by default, and both would fight over CPU governor
  # policy, so power-profiles-daemon stays off.
  services.auto-cpufreq.enable = true;
  services.power-profiles-daemon.enable = false;

  # Governor profiles mirroring macOS lowpowermode: powersave, prefer-power EPP
  # and no turbo on battery; performance, prefer-performance EPP and turbo auto on
  # AC.
  services.auto-cpufreq.settings = {
    battery = {
      energy_performance_preference = "power";
      governor = "powersave";
      turbo = "never";
    };
    charger = {
      energy_performance_preference = "performance";
      governor = "performance";
      turbo = "auto";
    };
  };

  # Charge cap: hold the pack at 80 % and resume at 75 % where the battery
  # exposes the standard power_supply charge-control attributes.  Hardware
  # without the attributes is reported rather than failed, so the switch still
  # succeeds there.  macOS converges the same ceiling through the `battery` CLI.
  system.activationScripts.nixosConfigureChargeLimit.text = lib.mkAfter ''
    ${nixosStep "charge_limit" [ "/sys/class/power_supply" ]}
  '';

  # Keep the machine awake with the lid closed on every power source, so
  # long-running agents and remote-desktop sessions survive a closed panel;
  # linux.nix already disables idle sleep on AC and battery.
  services.logind.settings.Login = {
    HandleLidSwitch = "ignore";
    HandleLidSwitchDocked = "ignore";
    HandleLidSwitchExternalPower = "ignore";
  };

  # TCP keepalive parity with macOS pmset tcpkeepalive=1, so SSH tunnels and
  # remote-desktop connections survive idle periods: first probe after 60 s, then
  # every 10 s, dropped after 6 consecutive failures.
  boot.kernel.sysctl = {
    "net.ipv4.tcp_keepalive_intvl" = 10;
    "net.ipv4.tcp_keepalive_probes" = 6;
    "net.ipv4.tcp_keepalive_time" = 60;
  };

  # xrdp serves RDP to any client.  defaultWindowManager starts a GNOME session per
  # connection, each with its own isolated X11 session, which avoids input
  # conflicts; openFirewall opens TCP 3389, blocked by the default deny policy
  # otherwise.
  services.xrdp = {
    defaultWindowManager = "${pkgs.gnome-session}/bin/gnome-session";
    enable = true;
    openFirewall = true;
  };

  # physlock locks the keyboard at the driver layer for cleaning: the console
  # switches to a blank text screen and the password unlocks it.
  services.physlock = {
    enable = true;
    allowAnyUser = true;
  };

  # Steam: hardware.graphics.enable32Bit brings the 32-bit Mesa/Vulkan drivers its
  # game runtime needs, and programs.steam.enable wires udev rules, runtime
  # libraries, and the binary.  No preview channel exists as a module option, so
  # this tracks stable.
  hardware.graphics.enable32Bit = true;
  programs.steam.enable = true;

  # Registry-driven GUI app auto-start: converges every app to its declared
  # XDG-autostart state, neutralizing any app-shipped .desktop (e.g.
  # steam.desktop) so only our mechanism remains.
  system.activationScripts.nixosConfigureAppAutostart.text = lib.mkAfter ''
    ${nixosStep "app_autostart" [ "${pkgs.bash}/bin/bash" ]}
  '';

  # Registry-driven menu-bar and tray icon convergence, mirroring the macOS
  # mechanism.  Most entries are omitted on NixOS, so this no-ops by default.
  system.activationScripts.nixosConfigureMenuBar.text = lib.mkAfter ''
    ${nixosStep "menu_bar" [ "${pkgs.bash}/bin/bash" ]}
  '';

  # EasyEffects: PipeWire audio processing GUI.  Add a Limiter or Compressor under
  # Effects > Output; preset vaults such as Digitalone1/EasyEffects-Presets clone
  # into ~/.local/share/easyeffects/output/.
}
