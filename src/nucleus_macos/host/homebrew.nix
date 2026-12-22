# src/nucleus_macos/host/homebrew.nix - Homebrew package declarations for the MacBook host.
{
  config,
  lib,
  username,
  homebrew-core,
  homebrew-cask,
  openai-tools,
  smudge-smudge,
  ...
}:
let
  # Package overlap decisions are centralized in src/nucleus/core/default.nix.
  coreManagedBrews = config.nucleus.macos.homebrew.brews;
  coreManagedCasks = config.nucleus.macos.homebrew.casks;
  staticManagedBrews = [
    "curl" # WHY: pre-existing Homebrew install/dependency kept declared to avoid disruptive zap removal and reconcile bundle/check state with host intent.
    "displayplacer" # CLI display arrangement tool
    "git" # WHY: pre-existing Homebrew install (brew leaf, on PATH) kept declared to avoid disruptive zap removal and reconcile bundle/check state; core routes git CLI to nixpkgs by policy but retained in Homebrew brews here for host stability (ownership consolidation separate).
    "openai/tools/softnet" # Runtime dependency of tart; must be declared to survive brew bundle --zap cleanup
    "openai/tools/tart" # macOS VM hypervisor using Apple Virtualization.framework (requires code-signed binary)
    "sdl2" # WHY: provided by homebrew-core `sdl2-compat` alias and required by managed `czkawka`/installed `ffmpeg`; declaring it keeps the provider in the Brewfile and prevents zap cleanup refusal/failure.
    "smudge/smudge/nightlight" # Night Shift schedule & temperature control
    "sqlite" # SQLite library; needed by qmd setCustomSQLite for sqlite-vec extension support
  ];

  managedBrews = builtins.sort (a: b: a < b) (lib.unique (staticManagedBrews ++ coreManagedBrews));

  # Dual-source casks (Google Chrome, VS Code, VLC) come from core/default.nix and are
  # merged below so backend switches stay centralized.
  # Google Gemini is not managed here: its global launcher competes with
  # Raycast and exposes no declarative preference key to reserve Option+Space.
  staticManagedCasks = [
    "alt-tab" # Windows-style alt-tab switcher
    "appcleaner" # Thorough app uninstaller
    "battery" # Apple Silicon charge-limit manager (maintains 80% cap)
    "blackhole-2ch" # Virtual audio driver for system-wide audio loopback (CamillaDSP capture)
    "betterdisplay" # Advanced display management and virtual screens
    "chrome-remote-desktop-host" # Headless remote-desktop receiver
    "coolterm" # Serial terminal
    "fuse-t" # kext-free FUSE library rclone loads on macOS 27; mounts through a local NFSv4 server with no file system extension to approve (macFUSE's FSKit enablement kept reverting, 2026-10-14)
    "gimp" # Raster image editor; macOS-only cask (nixpkgs gimp is Linux-only)
    "google-chrome@canary" # Chrome dev channel for web testing
    "keka" # Graphical archiver with 7-Zip backend support
    "keyboardcleantool" # Blocks all keyboard and TouchBar input for cleaning
    "linearmouse" # Per-device mouse/trackpad scrolling behavior and sensitivity
    "lulu" # Outbound network firewall
    "middleclick" # Three/four-finger middle-click gesture helper
    "mounty" # NTFS auto-mounter for ntfs-3g drives; depends on fuse-t
    "orbstack" # Docker/Linux VM runtime (faster than Docker Desktop)
    "parsec" # Low-latency remote gaming / desktop streaming
    "raycast" # Spotlight replacement and launcher
    "steam" # Game distribution and launcher platform
    "telegram-desktop@beta" # Telegram beta channel; kept static (no exact nixpkgs beta mapping)
    "whatsapp@beta" # WhatsApp pre-release client
  ];

  # QtPass goes to nixpkgs on macOS through
  # nucleus.packages.selection.backendOverrides in core/default.nix, because the cask
  # is not notarized. Windows uses WinGet IJHack.QtPass.
  managedCasks = builtins.sort (a: b: a < b) (lib.unique (staticManagedCasks ++ coreManagedCasks));
in
{

  # nix-homebrew pins the Homebrew binary and every tap definition through
  # flake.lock, so taps are declared here rather than derived from the packages.
  nix-homebrew = {
    enable = true;
    user = username;
    autoMigrate = true;
    mutableTaps = false;
    taps = {
      "homebrew/homebrew-core" = homebrew-core;
      "homebrew/homebrew-cask" = homebrew-cask;
      "openai/homebrew-tools" = openai-tools;
      "smudge/homebrew-smudge" = smudge-smudge;
    };
    trust = {
      # WHY: openai tart depends on openai/tools/softnet, so both are owned and
      # trusted through openai/tools; cirruslabs/homebrew-cli is not needed for
      # managed formulae and its stale softnet/tart definitions conflicted with
      # openai ownership under brew 7.
      taps = [
        "openai/tools"
      ];
      formulae = [
        "smudge/smudge/nightlight"
      ];
    };
  };

  homebrew = {
    enable = true;

    onActivation.autoUpdate = false; # prevent network calls during activation
    onActivation.cleanup = "zap"; # remove unlisted formulae/casks and their data
    onActivation.upgrade = false; # prevent network calls during activation

    # WHY: --force: newer brew-bundle (Homebrew 4.x) requires --force when
    # --cleanup would uninstall packages unattended; activation runs under
    # sudo with no TTY to confirm.
    onActivation.extraFlags = [ "--force" ];

    taps = builtins.attrNames config.nix-homebrew.taps;
    brews = managedBrews;
    casks = managedCasks;

    # The managed user must be signed in to the App Store.
    masApps = {
      # Mac App Store only, so masApps is the only declarative install surface.
      Amphetamine = 937984704;
    };
  };
}
