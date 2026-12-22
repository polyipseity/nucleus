# Cross-platform shared package set.
{
  config,
  lib,
  pkgs,
  options,
  hostName,
  treefmtPackage ? null,
  ...
}:
let
  # Shared package registry. Each package is declared once with its full
  # cross-platform metadata. `nixpkgs` is the attribute name, `homebrew` is an
  # optional { kind = "formula"|"cask"; name }, `winget` an optional WinGet id.
  # `platforms` filters the nix provisioning axis and defaults to both darwin
  # and linux. `enable` is a per-host provisioning map, distinct from
  # `platforms`, and an absent host defaults to enabled so new hosts cannot
  # silently diverge. cli routes to nixpkgs, gui to Homebrew on macOS and to
  # nixpkgs on NixOS; any GUI component makes an entry gui.
  # pkgs.cargo must not be added: it conflicts with pkgs.rustup over bin/cargo.
  # installCargoBinstallPackages takes cargo as a store-path argument.
  # Entries are byte-ordered by name, so `@canary` suffixes sort after their
  # neighbours instead of grouping with them; test_registry_names_sorted in
  # tests/src/nucleus/core/package-parity-tests.nix enforces it.
  managedPackages = {
    "7zip" = {
      category = "cli";
      homebrew = {
        kind = "formula";
        name = "p7zip";
      };
      nixpkgs = "p7zip";
      winget = "7zip.7zip";
    };
    R = {
      category = "cli";
      nixpkgs = "R";
      # WHY: single wrapped R keeps the T16-confirmed package set explicit and
      # avoids ad-hoc per-user installs.
      nixpkgsPackage = (import ../../nucleus_packages/r.nix { inherit pkgs; }).R;
      winget = "RProject.R";
    };
    actionlint = {
      category = "cli";
      homebrew = {
        kind = "formula";
        name = "actionlint";
      };
      nixpkgs = "actionlint";
      winget = "rhysd.actionlint";
    };
    alsa-utils = {
      category = "cli";
      platforms = [ "linux" ];
      nixpkgs = "alsa-utils";
    };
    "android-tools" = {
      category = "cli";
      homebrew = {
        kind = "formula";
        name = "android-platform-tools";
      };
      nixpkgs = "android-tools";
      winget = "Google.PlatformTools";
    };
    asciinema = {
      category = "cli";
      nixpkgs = "asciinema";
    };
    audacity = {
      # WHY: audacity is 4.x; audacity_3 legacy, unused; no preview pkg.
      category = "gui";
      homebrew = {
        kind = "cask";
        name = "audacity";
      };
      nixpkgs = "audacity";
      winget = "Audacity.Audacity";
    };
    bat = {
      category = "cli";
      homebrew = {
        kind = "formula";
        name = "bat";
      };
      nixpkgs = "bat";
      winget = "sharkdp.bat";
    };
    blender = {
      category = "gui";
      homebrew = {
        kind = "cask";
        name = "blender";
      };
      nixpkgs = "blender";
      winget = "BlenderFoundation.Blender";
    };
    bottom = {
      category = "cli";
      homebrew = {
        kind = "formula";
        name = "bottom";
      };
      nixpkgs = "bottom";
      winget = "Clement.bottom";
    };
    bun = {
      category = "cli";
      homebrew = {
        kind = "formula";
        name = "bun";
      };
      nixpkgs = "bun";
      winget = "Oven-sh.Bun";
    };
    caddy = {
      category = "cli";
      homebrew = {
        kind = "formula";
        name = "caddy";
      };
      nixpkgs = "caddy";
      winget = "CaddyServer.Caddy";
    };
    camilladsp = {
      category = "cli";
      nixpkgs = "camilladsp";
    };
    "cargo-binstall" = {
      category = "cli";
      nixpkgs = "cargo-binstall";
    };
    "cargo-cache" = {
      category = "cli";
      nixpkgs = "cargo-cache";
    };
    "cargo-nextest" = {
      category = "cli";
      nixpkgs = "cargo-nextest";
    };
    "check-jsonschema" = {
      category = "cli";
      nixpkgs = "check-jsonschema";
    };
    "chrome-remote-desktop" = {
      # nixpkgs has no attr for this (nixpkgs#34084), so NixOS installs nothing.
      category = "gui";
      homebrew = {
        kind = "cask";
        name = "chrome-remote-desktop-host";
      };
      winget = "Google.ChromeRemoteDesktopHost";
    };
    claude-code = {
      category = "cli";
      homebrew = {
        kind = "cask";
        name = "claude-code";
      };
      nixpkgs = "claude-code";
      winget = "Anthropic.ClaudeCode";
    };
    clink = {
      # WinGet-only: no Homebrew cask exists and no nixpkgs attr; Windows installs via WinGet.
      category = "cli";
      winget = "chrisant996.Clink";
    };
    codex = {
      # WHY: config-only. Every install carrier is disabled; the LiteLLM slot in
      # ~/.codex/config.toml is provisioned by provisionHarnessModels instead.
      enable = {
        MacBook = false;
        NixOS = false;
        Windows = false;
      };
      category = "cli";
      homebrew = {
        kind = "cask";
        name = "codex";
      };
      nixpkgs = "codex";
      winget = "OpenAI.Codex";
    };
    cursor = {
      # Single source of truth for Cursor enable/disable. Every host is listed
      # and disabled, since an omitted host would default to enabled.
      enable = {
        MacBook = false;
        NixOS = false;
        Windows = false;
      };
      category = "gui";
      homebrew = {
        kind = "cask";
        name = "cursor";
      };
      # WHY: code-cursor is Linux-only (AppImage repack); macOS uses the Homebrew cask.
      nixpkgs = "code-cursor";
      winget = "Anysphere.Cursor";
    };
    czkawka = {
      category = "gui";
      homebrew = {
        kind = "formula";
        name = "czkawka";
      };
      nixpkgs = "czkawka";
      winget = "qarmin.czkawka.cli";
    };
    deadnix = {
      category = "cli";
      nixpkgs = "deadnix";
    };
    deep-filter = {
      category = "cli";
      # WHY: pinned upstream release binary; not in nixpkgs as CLI.
      nixpkgs = "deep-filter";
      nixpkgsPackage = pkgs.deep-filter;
    };
    deno = {
      category = "cli";
      nixpkgs = "deno";
      winget = "DenoLand.Deno";
    };
    desktoppr = {
      category = "cli";
      platforms = [ "darwin" ];
      nixpkgs = "desktoppr";
    };
    direnv = {
      category = "cli";
      homebrew = {
        kind = "formula";
        name = "direnv";
      };
      nixpkgs = "direnv";
      winget = "direnv.direnv";
    };
    "discord@canary" = {
      category = "gui";
      homebrew = {
        kind = "cask";
        name = "discord@canary";
      };
      nixpkgs = "discord-canary";
      winget = "Discord.Discord.Canary";
    };
    docker = {
      category = "cli";
      # WHY: the gateway needs a Docker CLI on every host. macOS keeps OrbStack
      # as the daemon, so there is no Homebrew cask here; Windows uses the
      # WinGet desktop app and NixOS runs the system daemon.
      nixpkgs = "docker";
      winget = "Docker.DockerDesktop";
    };
    dos2unix = {
      category = "cli";
      homebrew = {
        kind = "formula";
        name = "dos2unix";
      };
      nixpkgs = "dos2unix";
      winget = "waterlan.dos2unix";
    };
    "dotnet-runtime-6" = {
      category = "cli";
      homebrew = {
        kind = "formula";
        name = "dotnet";
      };
      nixpkgs = "dotnetCorePackages.runtime_6_0";
      winget = "Microsoft.DotNet.Runtime.6";
    };
    dsc = {
      # WHY: Microsoft.DSC.Preview's newest WinGet manifest is 3.2.13, older than
      # stable 3.3.0, so the newest channel available is stable.
      category = "cli";
      winget = "Microsoft.DSC";
    };
    duti = {
      category = "cli";
      platforms = [ "darwin" ];
      nixpkgs = "duti";
    };
    "equaliser" = {
      category = "cli";
      platforms = [ "darwin" ];
    };
    exiftool = {
      category = "cli";
      homebrew = {
        kind = "formula";
        name = "exiftool";
      };
      nixpkgs = "perlPackages.ImageExifTool";
      winget = "OliverBetz.ExifTool";
    };
    eza = {
      category = "cli";
      homebrew = {
        kind = "formula";
        name = "eza";
      };
      nixpkgs = "eza";
      winget = "eza-community.eza";
    };
    fd = {
      category = "cli";
      homebrew = {
        kind = "formula";
        name = "fd";
      };
      nixpkgs = "fd";
      winget = "sharkdp.fd";
    };
    ffmpeg = {
      category = "cli";
      homebrew = {
        kind = "formula";
        name = "ffmpeg";
      };
      nixpkgs = "ffmpeg-full";
      winget = "Gyan.FFmpeg";
    };
    "font-awesome" = {
      category = "cli";
      homebrew = {
        kind = "cask";
        name = "font-fontawesome";
      };
      nixpkgs = "font-awesome";
    };
    fzf = {
      category = "cli";
      homebrew = {
        kind = "formula";
        name = "fzf";
      };
      nixpkgs = "fzf";
      winget = "junegunn.fzf";
    };
    gh = {
      category = "cli";
      homebrew = {
        kind = "formula";
        name = "gh";
      };
      nixpkgs = "gh";
      winget = "GitHub.cli";
    };
    ghostscript = {
      category = "cli";
      homebrew = {
        kind = "formula";
        name = "ghostscript";
      };
      nixpkgs = "ghostscript";
    };
    gimp = {
      category = "gui";
      homebrew = {
        kind = "cask";
        name = "gimp";
      };
      nixpkgs = "gimp";
      winget = "GIMP.GIMP";
    };
    git = {
      category = "cli";
      homebrew = {
        kind = "formula";
        name = "git";
      };
      nixpkgs = "gitFull";
      winget = "Git.Git";
    };
    git-filter-repo = {
      category = "cli";
      nixpkgs = "git-filter-repo";
      # WHY: WinGet carries no manifest; Windows installs it from the uv tool list.
    };
    git-lfs = {
      category = "cli";
      nixpkgs = "git-lfs";
      winget = "GitHub.GitLFS";
    };
    glaxnimate = {
      # WHY: three hosts, three carriers, none of them shared. nixpkgs carries
      # 0.6.0 for Linux only and no cask or WinGet package exists, so macOS
      # builds the app from KDE's arm64 dmg and Windows installs KDE's portable
      # 7z through a nucleus Scoop manifest. The 0.6.0 binaries come from KDE's
      # release server.
      category = "gui";
      nixpkgs = "glaxnimate";
    };
    gnupg = {
      category = "cli";
      homebrew = {
        kind = "formula";
        name = "gnupg";
      };
      nixpkgs = "gnupg";
      winget = "GnuPG.GnuPG";
    };
    "google-chrome" = {
      category = "gui";
      homebrew = {
        kind = "cask";
        name = "google-chrome";
      };
      nixpkgs = "google-chrome";
      winget = "Google.Chrome";
    };
    "google-chrome@canary" = {
      # Why the stable attr is not the canary path: the canary ships via the
      # Homebrew cask on macOS and WinGet canary on Windows.
      category = "gui";
      homebrew = {
        kind = "cask";
        name = "google-chrome@canary";
      };
      nixpkgs = "google-chrome";
      winget = "Google.Chrome.Canary";
    };
    imagemagick = {
      category = "cli";
      homebrew = {
        kind = "formula";
        name = "imagemagick";
      };
      nixpkgs = "imagemagick";
      winget = "ImageMagick.ImageMagick";
    };
    inter = {
      category = "cli";
      homebrew = {
        kind = "cask";
        name = "font-inter";
      };
      nixpkgs = "inter";
    };
    iterm2 = {
      category = "gui";
      platforms = [ "darwin" ];
      homebrew = {
        kind = "cask";
        name = "iterm2";
      };
      nixpkgs = "iterm2";
    };
    jdk = {
      category = "cli";
      homebrew = {
        kind = "formula";
        name = "openjdk@25";
      };
      nixpkgs = "jdk";
      winget = "EclipseAdoptium.Temurin.25.JDK";
    };
    jellyfin = {
      category = "cli";
      homebrew = {
        kind = "formula";
        name = "jellyfin";
      };
      nixpkgs = "jellyfin";
      winget = "Jellyfin.Server";
    };
    "jetbrains-mono-nerd-font" = {
      category = "cli";
      homebrew = {
        kind = "cask";
        name = "font-jetbrains-mono-nerd-font";
      };
      nixpkgs = "nerd-fonts.jetbrains-mono";
      winget = "DEVCOM.JetBrainsMonoNerdFont";
    };
    jq = {
      category = "cli";
      homebrew = {
        kind = "formula";
        name = "jq";
      };
      nixpkgs = "jq";
      winget = "jqlang.jq";
    };
    krita = {
      category = "gui";
      homebrew = {
        kind = "cask";
        name = "krita";
      };
      nixpkgs = "krita";
      winget = "KDE.Krita";
    };
    krokiet = {
      # WinGet-only: no Homebrew cask exists and no nixpkgs attr; Windows installs via WinGet.
      category = "gui";
      winget = "qarmin.krokiet";
    };
    libnotify = {
      # Linux desktop notifications go through notify-send. macOS keeps the
      # built-in osascript backend, so this package stays Linux-only.
      category = "cli";
      platforms = [ "linux" ];
      nixpkgs = "libnotify";
    };
    libreoffice = {
      category = "gui";
      homebrew = {
        kind = "cask";
        name = "libreoffice";
      };
      nixpkgs = "libreoffice";
      winget = "TheDocumentFoundation.LibreOffice";
    };
    litellm = {
      category = "cli";
      nixpkgs = "litellm";
    };
    llvm = {
      # The top-level LLVM meta-package, distinct from the llvmPackages.* base entries.
      category = "cli";
      homebrew = {
        kind = "formula";
        name = "llvm";
      };
      nixpkgs = "llvmPackages_latest.llvm";
      winget = "LLVM.LLVM";
    };
    "llvm-clang" = {
      category = "cli";
      nixpkgs = "llvmPackages.clang";
    };
    "llvm-lld" = {
      category = "cli";
      nixpkgs = "llvmPackages.lld";
    };
    "llvm-lldb" = {
      category = "cli";
      nixpkgs = "llvmPackages.lldb";
    };
    mas = {
      category = "cli";
      homebrew = {
        kind = "formula";
        name = "mas";
      };
      platforms = [ "darwin" ];
    };
    mat2 = {
      category = "cli";
      nixpkgs = "mat2";
    };
    mold = {
      category = "cli";
      nixpkgs = "mold";
    };
    "musicbrainz-picard" = {
      category = "gui";
      homebrew = {
        kind = "cask";
        name = "musicbrainz-picard";
      };
      nixpkgs = "picard";
      winget = "MusicBrainz.Picard";
    };
    ncdu = {
      category = "cli";
      nixpkgs = "ncdu";
    };
    neovim = {
      category = "cli";
      homebrew = {
        kind = "formula";
        name = "neovim";
      };
      nixpkgs = "neovim";
      winget = "Neovim.Neovim";
    };
    nickel = {
      category = "cli";
      nixpkgs = "nickel";
    };
    "nix-index" = {
      category = "cli";
      nixpkgs = "nix-index";
    };
    nixd = {
      category = "cli";
      nixpkgs = "nixd";
    };
    nixf = {
      category = "cli";
      nixpkgs = "nixf";
    };
    nixfmt = {
      category = "cli";
      nixpkgs = "nixfmt";
    };
    nls = {
      category = "cli";
      nixpkgs = "nls";
    };
    "noto-sans-cjk-sc" = {
      category = "cli";
      homebrew = {
        kind = "cask";
        name = "font-noto-sans-cjk-sc";
      };
      nixpkgs = "noto-fonts-cjk-sans";
    };
    "noto-sans-cjk-tc" = {
      category = "cli";
      homebrew = {
        kind = "cask";
        name = "font-noto-sans-cjk-tc";
      };
      nixpkgs = "noto-fonts-cjk-sans";
    };
    "noto-serif-cjk-sc" = {
      category = "cli";
      homebrew = {
        kind = "cask";
        name = "font-noto-serif-cjk-sc";
      };
      nixpkgs = "noto-fonts-cjk-serif";
    };
    "noto-serif-cjk-tc" = {
      category = "cli";
      homebrew = {
        kind = "cask";
        name = "font-noto-serif-cjk-tc";
      };
      nixpkgs = "noto-fonts-cjk-serif";
    };
    "obs-studio" = {
      # Stable OBS Studio: nixpkgs has no beta channel, so stable is uniform.
      category = "gui";
      homebrew = {
        kind = "cask";
        name = "obs";
      };
      nixpkgs = "obs-studio";
      winget = "OBSProject.OBSStudio";
    };
    obsidian = {
      category = "gui";
      homebrew = {
        kind = "cask";
        name = "obsidian";
      };
      nixpkgs = "obsidian";
      winget = "Obsidian.Obsidian";
    };
    ollama = {
      category = "cli";
      homebrew = {
        kind = "formula";
        name = "ollama";
      };
      nixpkgs = "ollama";
      winget = "Ollama.Ollama";
    };
    opencode = {
      category = "cli";
      homebrew = {
        kind = "formula";
        name = "opencode";
      };
      nixpkgs = "opencode";
      winget = "Anomaly.OpenCode";
    };
    packer = {
      category = "cli";
      homebrew = {
        kind = "formula";
        name = "packer";
      };
      nixpkgs = "packer";
      winget = "Hashicorp.Packer";
    };
    parsec = {
      # macOS cask is in src/nucleus_macos/host/homebrew.nix; no nixpkgs attr, so it is not on nixpkgs.
      category = "gui";
      homebrew = {
        kind = "cask";
        name = "parsec";
      };
      winget = "Parsec.Parsec";
    };
    pass = {
      category = "cli";
      homebrew = {
        kind = "formula";
        name = "pass";
      };
      nixpkgs = "pass";
      # WHY: pass-otp is not a top-level attr and pass loads it from
      # SYSTEM_EXTENSION_DIR. Contributing both would collide on bin/pass, so
      # the wrapper replaces the plain attr. `nixpkgs` stays the probe.
      nixpkgsPackage = pkgs.pass.withExtensions (extensions: [ extensions.pass-otp ]);
    };
    "pay-respects" = {
      category = "cli";
      nixpkgs = "pay-respects";
    };
    "pi-coding-agent" = {
      category = "cli";
      nixpkgs = "pi-coding-agent";
    };
    pinact = {
      category = "cli";
      homebrew = {
        kind = "formula";
        name = "pinact";
      };
      nixpkgs = "pinact";
      winget = "suzuki-shunsuke.pinact";
    };
    "pinentry_mac" = {
      category = "cli";
      platforms = [ "darwin" ];
      nixpkgs = "pinentry_mac";
    };
    postgresql = {
      category = "cli";
      nixpkgs = "postgresql_18";
      winget = "PostgreSQL.PostgreSQL.18";
    };
    powersession = {
      # WHY: absent from nixpkgs, so disable nix routing on the other hosts.
      enable = {
        MacBook = false;
        NixOS = false;
        Windows = true;
      };
      category = "cli";
      homebrew = {
        kind = "formula";
        name = "powersession";
      };
      winget = "Watfaq.PowerSession";
    };
    powershell = {
      category = "cli";
      homebrew = {
        kind = "formula";
        name = "powershell";
      };
      nixpkgs = "powershell";
      winget = "Microsoft.PowerShell";
    };
    powertoys = {
      category = "gui";
      platforms = [ "linux" ];
      homebrew = {
        kind = "cask";
        name = "powertoys";
      };
      winget = "Microsoft.PowerToys";
    };
    prek = {
      category = "cli";
      homebrew = {
        kind = "formula";
        name = "prek";
      };
      nixpkgs = "prek";
      winget = "j178.Prek";
    };
    pulseview = {
      # WHY: not in homebrew-core; nixpkgs builds cleanly on macOS/Linux. Windows provisioned via WinGet Sigrok.PulseView.
      category = "gui";
      nixpkgs = "pulseview";
      winget = "Sigrok.PulseView";
    };
    python = {
      category = "cli";
      homebrew = {
        kind = "formula";
        name = "python";
      };
      nixpkgs = "python3";
      # WHY: the managed python3 is what `nucleus test` runs its suites through,
      # and it carries the YAML and lint packages because the test preflight and
      # writing-lint both need them.
      nixpkgsPackage = import ../config/python-env.nix { inherit pkgs; };
      winget = "Python.Python.3.13";
    };
    qemu = {
      category = "cli";
      homebrew = {
        kind = "formula";
        name = "qemu";
      };
      nixpkgs = "qemu";
    };
    qtpass = {
      # WHY: the cask is broken on macOS, so route it to nixpkgs there.
      category = "gui";
      nixpkgs = "qtpass";
      winget = "IJHack.QtPass";
    };
    quarto = {
      category = "cli";
      nixpkgs = "quarto";
      winget = "Posit.Quarto";
    };
    radian = {
      category = "cli";
      nixpkgs = "radian";
      nixpkgsPackage = (import ../../nucleus_packages/r.nix { inherit pkgs; }).radian;
    };
    rclone = {
      category = "cli";
      homebrew = {
        kind = "formula";
        name = "rclone";
      };
      nixpkgs = "rclone";
      winget = "Rclone.Rclone";
    };
    rectangle = {
      category = "gui";
      platforms = [ "darwin" ];
      homebrew = {
        kind = "cask";
        name = "rectangle";
      };
      nixpkgs = "rectangle";
    };
    redis = {
      category = "cli";
      nixpkgs = "redis";
      winget = "Redis.Redis";
    };
    rimsort = {
      category = "gui";
      nixpkgs = "rimsort";
      winget = "RimSort.RimSort";
    };
    rip2 = {
      category = "cli";
      homebrew = {
        kind = "formula";
        name = "rip2";
      };
      nixpkgs = "rip2";
    };
    ripgrep = {
      category = "cli";
      homebrew = {
        kind = "formula";
        name = "ripgrep";
      };
      nixpkgs = "ripgrep";
      winget = "BurntSushi.ripgrep";
    };
    ruff = {
      category = "cli";
      homebrew = {
        kind = "formula";
        name = "ruff";
      };
      nixpkgs = "ruff";
      winget = "astral-sh.ruff";
    };
    rumdl = {
      category = "cli";
      homebrew = {
        kind = "formula";
        name = "rumdl";
      };
      nixpkgs = "rumdl";
      winget = "rvben.rumdl";
    };
    rustup = {
      category = "cli";
      homebrew = {
        kind = "formula";
        name = "rustup";
      };
      nixpkgs = "rustup";
      winget = "Rustlang.Rustup";
    };
    rv = {
      # WHY: R project package manager; Windows provisions via WinGet, POSIX
      # workflow is handled in T18.
      enable = {
        MacBook = false;
        NixOS = false;
        Windows = true;
      };
      category = "cli";
      winget = "A2-Ai.rv";
    };
    "sandbox-runtime" = {
      category = "cli";
      nixpkgs = "sandbox-runtime";
    };
    sccache = {
      category = "cli";
      homebrew = {
        kind = "formula";
        name = "sccache";
      };
      nixpkgs = "sccache";
      winget = "Mozilla.sccache";
    };
    scoop = {
      category = "cli";
      platforms = [ "linux" ];
      homebrew = {
        kind = "formula";
        name = "scoop";
      };
    };
    shellcheck = {
      category = "cli";
      homebrew = {
        kind = "formula";
        name = "shellcheck";
      };
      nixpkgs = "shellcheck";
      winget = "koalaman.shellcheck";
    };
    shfmt = {
      category = "cli";
      homebrew = {
        kind = "formula";
        name = "shfmt";
      };
      nixpkgs = "shfmt";
      # WHY: shfmt is a single static binary; no separate macOS cask exists.
      winget = "mvdan.shfmt";
    };
    shotcut = {
      # WHY: all three carriers publish stable releases only, so there is no channel to prefer.
      category = "gui";
      homebrew = {
        kind = "cask";
        name = "shotcut";
      };
      nixpkgs = "shotcut";
      winget = "Meltytech.Shotcut";
    };
    sigrok-cli = {
      # WHY: absent from WinGet; provisioned via Scoop custom bucket on Windows.
      category = "cli";
      homebrew = {
        kind = "formula";
        name = "sigrok-cli";
      };
      nixpkgs = "sigrok-cli";
    };
    sops = {
      category = "cli";
      homebrew = {
        kind = "formula";
        name = "sops";
      };
      nixpkgs = "sops";
      winget = "SecretsOPerationS.SOPS";
    };
    "source-serif" = {
      category = "cli";
      homebrew = {
        kind = "cask";
        name = "font-source-serif";
      };
      nixpkgs = "source-serif";
    };
    sqlite = {
      category = "cli";
      nixpkgs = "sqlite";
      winget = "SQLite.SQLite";
    };
    "ssh-to-age" = {
      category = "cli";
      nixpkgs = "ssh-to-age";
    };
    starship = {
      category = "cli";
      homebrew = {
        kind = "formula";
        name = "starship";
      };
      nixpkgs = "starship";
      winget = "Starship.Starship";
    };
    stats = {
      category = "gui";
      platforms = [ "darwin" ];
      homebrew = {
        kind = "cask";
        name = "stats";
      };
      nixpkgs = "stats";
    };
    steam = {
      # WHY: NixOS installs Steam through programs.steam.enable, which puts
      # pkgs.steam and its steam-run wrapper in environment.systemPackages and
      # turns on hardware.steam-hardware, so the registry must not add pkgs.steam
      # there as well.
      enable = {
        NixOS = false;
      };
      category = "gui";
      homebrew = {
        kind = "cask";
        name = "steam";
      };
      nixpkgs = "steam";
      winget = "Valve.Steam";
    };
    steamcmd = {
      category = "cli";
      nixpkgs = "steamcmd";
      winget = "Valve.SteamCMD";
    };
    stirling-pdf = {
      # WHY the desktop variant: Stirling-PDF's GUI build is the Tauri app
      # (`stirling-pdf-desktop`), and it starts its own local server only while
      # the app runs. The headless server attr (`stirling-pdf`) is deliberately
      # not deployed, because a host-wide daemon would need its own service
      # entry and a reserved port.
      category = "gui";
      homebrew = {
        kind = "cask";
        name = "stirling-pdf";
      };
      nixpkgs = "stirling-pdf";
      nixpkgsPackage = pkgs.stirling-pdf-desktop;
      winget = "StirlingTools.StirlingPDF";
    };
    taplo = {
      category = "cli";
      homebrew = {
        kind = "formula";
        name = "taplo";
      };
      nixpkgs = "taplo";
      winget = "tamasfe.taplo";
    };
    "telegram@beta" = {
      category = "gui";
      homebrew = {
        kind = "cask";
        name = "telegram-desktop@beta";
      };
      nixpkgs = "telegram-desktop";
      winget = "Telegram.TelegramDesktop.Beta";
    };
    treefmt = {
      category = "cli";
      nixpkgs = "treefmt";
    }
    // lib.optionalAttrs (treefmtPackage != null) { nixpkgsPackage = treefmtPackage; };
    ty = {
      category = "cli";
      homebrew = {
        kind = "formula";
        name = "ty";
      };
      nixpkgs = "ty";
      winget = "astral-sh.ty";
    };
    typst = {
      category = "cli";
      homebrew = {
        kind = "formula";
        name = "typst";
      };
      nixpkgs = "typst";
      winget = "Typst.Typst";
    };
    "utm@beta" = {
      category = "gui";
      platforms = [ "darwin" ];
      homebrew = {
        kind = "cask";
        name = "utm@beta";
      };
      nixpkgs = "utm";
    };
    uv = {
      category = "cli";
      homebrew = {
        kind = "formula";
        name = "uv";
      };
      nixpkgs = "uv";
      winget = "astral-sh.uv";
    };
    # WHY no Homebrew key: the cask installs a signed pkg under /opt/vagrant,
    # which collides with the nixpkgs build mkPkgs already allows as unfree.
    vagrant = {
      category = "cli";
      nixpkgs = "vagrant";
      # The provider plugins are store gems, so the deployed binary is the
      # wrapper from src/nucleus_vm/vagrant-plugins.nix instead of pkgs.vagrant itself.
      nixpkgsPackage = vagrantPlugins.package;
      winget = "Hashicorp.Vagrant";
    };
    "visual-studio-code" = {
      category = "gui";
      homebrew = {
        kind = "cask";
        name = "visual-studio-code";
      };
      nixpkgs = "vscode";
      winget = "Microsoft.VisualStudioCode";
    };
    "visual-studio-code@insiders" = {
      # Also provisioned on Windows via WinGet; no attr for the insiders build.
      platforms = [ "darwin" ];
      category = "gui";
      homebrew = {
        kind = "cask";
        name = "visual-studio-code@insiders";
      };
      winget = "Microsoft.VisualStudioCode.Insiders";
    };
    vlc = {
      category = "gui";
      homebrew = {
        kind = "cask";
        name = "vlc";
      };
      nixpkgs = "vlc";
      winget = "VideoLAN.VLC";
    };
    wechat = {
      category = "gui";
      homebrew = {
        kind = "cask";
        name = "wechat";
      };
      nixpkgs = "wechat-uos";
      winget = "Tencent.WeChat.Universal";
    };
    "whatsapp-beta" = {
      # Allow-list is source-agnostic: the converter matches `settings.id`
      # regardless of `source: msstore`.
      category = "gui";
      homebrew = {
        kind = "cask";
        name = "whatsapp@beta";
      };
      winget = "9NBDXK71NK08";
    };
    # WHY: no `winget` id exists, so Windows takes the Scoop entry in
    # src/nucleus_packages/desired.json. Weights are pinned under `whisper`.
    whisper-cpp = {
      category = "cli";
      nixpkgs = "whisper-cpp";
    };
    "windows-terminal-preview" = {
      category = "gui";
      platforms = [ "linux" ];
      homebrew = {
        kind = "cask";
        name = "windows-terminal-preview";
      };
      winget = "Microsoft.WindowsTerminal.Preview";
    };
    winfsp = {
      category = "cli";
      platforms = [ "linux" ];
      homebrew = {
        kind = "formula";
        name = "winfsp";
      };
      winget = "WinFsp.WinFsp";
    };
    xquartz = {
      category = "gui";
      # WHY: the macOS X11 server, cask-only upstream. NixOS already runs
      # services.xserver and no Windows X server is managed, so darwin is the
      # only carrier that installs anything.
      platforms = [ "darwin" ];
      homebrew = {
        kind = "cask";
        name = "xquartz";
      };
      nixpkgs = "xquartz";
    };
    yamllint = {
      category = "cli";
      nixpkgs = "yamllint";
    };
    "yq-go" = {
      category = "cli";
      nixpkgs = "yq-go";
      winget = "MikeFarah.yq";
    };
    yt-dlp = {
      category = "cli";
      nixpkgs = "yt-dlp";
      winget = "yt-dlp.yt-dlp";
    };
    zizmor = {
      category = "cli";
      homebrew = {
        kind = "formula";
        name = "zizmor";
      };
      nixpkgs = "zizmor";
      winget = "zizmor.zizmor";
    };
    zoom = {
      category = "gui";
      homebrew = {
        kind = "cask";
        name = "zoom";
      };
      nixpkgs = "zoom-us";
      winget = "Zoom.Zoom";
    };
    zoxide = {
      category = "cli";
      homebrew = {
        kind = "formula";
        name = "zoxide";
      };
      nixpkgs = "zoxide";
      winget = "ajeetdsouza.zoxide";
    };
  };

  packageConfig = config.nucleus.packages.selection;
  managedPackageNames = builtins.attrNames managedPackages;

  # Provider plugins for Vagrant, pinned by hash and resolved per platform.
  vagrantPlugins = import ../../nucleus_vm/vagrant-plugins.nix { inherit lib pkgs; };

  # WHY: `enable` takes hostName explicitly, so the Windows set resolves anywhere Nix runs.
  managedPackageEnabledForHost =
    hostName: packageName:
    let
      entry = managedPackages.${packageName};
      enableMap =
        entry.enable or {
          MacBook = true;
          NixOS = true;
          Windows = true;
        };
    in
    enableMap.${hostName} or true;

  # WHY no fallback: `config.networking.hostName` is unset inside the embedded
  # Home Manager eval, where reading it silently yields "" and defeats `enable`.
  currentHost = hostName;
  enabledManagedPackageNames = builtins.filter (managedPackageEnabledForHost currentHost) managedPackageNames;

  # CLI to nixpkgs, GUI to homebrew. Any GUI component makes an entry gui.
  defaultBackendForCategory = category: if category == "cli" then "nixpkgs" else "homebrew";

  # Priority: overrides > policy > global backend.
  resolvePackageBackend =
    packageName:
    if builtins.hasAttr packageName packageConfig.backendOverrides then
      builtins.getAttr packageName packageConfig.backendOverrides
    else if packageConfig.backend == "policy" then
      defaultBackendForCategory managedPackages.${packageName}.category
    else
      packageConfig.backend;

  managedPackageBackends = builtins.listToAttrs (
    map (packageName: {
      name = packageName;
      value = resolvePackageBackend packageName;
    }) enabledManagedPackageNames
  );

  # Platform compatibility check. Default (absent) is both darwin and linux.
  managedPackagePlatformCompatible =
    packageName:
    let
      entry = managedPackages.${packageName};
      platforms =
        entry.platforms or [
          "darwin"
          "linux"
        ];
    in
    if pkgs.stdenv.hostPlatform.isDarwin then
      lib.elem "darwin" platforms
    else if pkgs.stdenv.hostPlatform.isLinux then
      lib.elem "linux" platforms
    else
      true;

  # WHY split: hasAttr/getAttr treat a dotted string as one literal top-level
  # name, so nested attrs such as "llvmPackages_latest.llvm" need a path list.
  nixPkgsAttrPath =
    packageName:
    let
      attr = managedPackages.${packageName}.nixpkgs or null;
    in
    if attr == null then [ ] else lib.strings.splitString "." attr;

  # WHY reject the empty path: hasAttrByPath would read it as the whole pkgs
  # attrset for an entry that has no `nixpkgs` attribute.
  nixPackageAttrPresent =
    packageName:
    nixPkgsAttrPath packageName != [ ] && lib.hasAttrByPath (nixPkgsAttrPath packageName) pkgs;

  # Derivation for a nixpkgs-routed entry. `nixpkgsPackage` overrides the
  # derivation while `nixpkgs` stays the availability probe.
  # WHY getAttrFromPath: unlike attrByPath with a null default it throws on a
  # missing path, so an unresolvable entry fails loudly.
  managedNixPackageDerivation =
    packageName:
    managedPackages.${packageName}.nixpkgsPackage
      or (lib.getAttrFromPath (nixPkgsAttrPath packageName) pkgs);

  # Managed packages routed to nixpkgs but absent from pkgs (platform-specific).
  missingNixPackageAttrs = builtins.filter (
    packageName:
    (managedPackages.${packageName}.nixpkgs or null) != null
    && managedPackagePlatformCompatible packageName
    && (
      if pkgs.stdenv.hostPlatform.isDarwin then
        managedPackageBackends.${packageName} == "nixpkgs"
      else
        true
    )
    && !(lib.hasAttrByPath (nixPkgsAttrPath packageName) pkgs)
  ) enabledManagedPackageNames;

  # Cross-platform nixpkgs packages. macOS respects backend selection; NixOS
  # takes every platform-compatible package. `platforms` is the platform rule for
  # both lists.
  # WHY the Linux list still probes meta.available: platforms is a coarse
  # darwin/linux filter, while some packages build for one Linux arch only.
  # meta.available reads lazily and does NOT trip check-meta's refusal assertion.
  # The darwin list does not probe it: an entry nixpkgs cannot provide on darwin
  # must carry platforms = [ "linux" ] instead, and the
  # `darwinUnavailableNixPackages` assertion below enforces exactly that.

  # Excluded: a programs.* module already contributes these, and a second
  # derivation would collide in buildEnv's paths. Windows still uses WinGet.
  posixProgramsProvidedPackages = [
    "neovim"
  ];

  managedNixPackages = map managedNixPackageDerivation (
    if pkgs.stdenv.hostPlatform.isDarwin then
      builtins.filter (
        name:
        (managedPackages.${name}.nixpkgs or null) != null
        && managedPackageBackends.${name} == "nixpkgs"
        && managedPackagePlatformCompatible name
        && nixPackageAttrPresent name
        && nixPackageAttrAvailable name
        && !(builtins.elem name posixProgramsProvidedPackages)
      ) enabledManagedPackageNames
    else
      builtins.filter (
        name:
        (managedPackages.${name}.nixpkgs or null) != null
        && managedPackagePlatformCompatible name
        && nixPackageAttrPresent name
        && nixPackageAttrAvailable name
        && !(builtins.elem name posixProgramsProvidedPackages)
      ) enabledManagedPackageNames
  );

  # Whether the managed package's nixpkgs attribute is actually available on
  # the current platform (checks meta.available, defaulting to true when the
  # attribute or its meta is missing).
  nixPackageAttrAvailable =
    packageName:
    let
      attr = managedPackages.${packageName}.nixpkgs;
    in
    ((lib.attrByPath (lib.strings.splitString "." attr) null pkgs).meta.available or true);

  # Packages the darwin nixpkgs list carries but cannot install: enabled here,
  # routed to nixpkgs, platform-compatible, attribute present, and unavailable in
  # the darwin package set. The darwin list no longer drops these on the
  # availability probe, so the registry must say so with platforms =
  # [ "linux" ] instead; the assertion in `config` names every entry that does
  # not. Empty off darwin, where `pkgs` does not hold the darwin package set.
  darwinUnavailableNixPackages = lib.optionals pkgs.stdenv.hostPlatform.isDarwin (
    builtins.filter (
      packageName:
      (managedPackages.${packageName}.nixpkgs or null) != null
      && managedPackageBackends.${packageName} == "nixpkgs"
      && managedPackagePlatformCompatible packageName
      && nixPackageAttrPresent packageName
      && !(nixPackageAttrAvailable packageName)
      && !(builtins.elem packageName posixProgramsProvidedPackages)
    ) enabledManagedPackageNames
  );

  managedHomebrewBrews = lib.optionals pkgs.stdenv.hostPlatform.isDarwin (
    builtins.filter (name: name != null) (
      map (
        packageName:
        let
          meta = managedPackages.${packageName};
        in
        # WHY: WinGet-only entries drop `homebrew` but still resolve to the
        # homebrew backend, so the kind guard skips them.
        if
          managedPackageBackends.${packageName} == "homebrew"
          && managedPackagePlatformCompatible packageName
          && (meta.homebrew or null) != null
          && meta.homebrew.kind == "formula"
        then
          meta.homebrew.name
        else
          null
      ) enabledManagedPackageNames
    )
  );

  managedHomebrewCasks = lib.optionals pkgs.stdenv.hostPlatform.isDarwin (
    builtins.filter (name: name != null) (
      map (
        packageName:
        let
          meta = managedPackages.${packageName};
        in
        if
          managedPackageBackends.${packageName} == "homebrew"
          && managedPackagePlatformCompatible packageName
          && (meta.homebrew or null) != null
          && meta.homebrew.kind == "cask"
        then
          meta.homebrew.name
        else
          null
      ) enabledManagedPackageNames
    )
  );

  sharedPackages =
    managedNixPackages
    # WHY: the flake overlay is the only source, and a plain nixpkgs eval
    # (the nixos-generators guest) does not carry it.
    ++ (lib.optionals (pkgs ? camillagui-backend) [ pkgs.camillagui-backend ])
    ++ (lib.optionals (pkgs ? rimsort) [ pkgs.rimsort ]);
in
{
  options.nucleus.packages.selection = {
    backend = lib.mkOption {
      type = lib.types.enum [
        "homebrew"
        "nixpkgs"
        "policy"
      ];
      default = "policy";
      description = ''
        Backend used for macOS packages that exist in both nixpkgs and
        Homebrew. "policy" follows default routing (CLI → nixpkgs,
        GUI → Homebrew/cask). Packages with any GUI component
        are classified as "gui".
      '';
    };

    backendOverrides = lib.mkOption {
      type = lib.types.attrsOf (
        lib.types.enum [
          "homebrew"
          "nixpkgs"
        ]
      );
      # WHY: qtpass's Homebrew cask is broken/notarized on macOS; route it to
      # nixpkgs (pkgs.qtpass) there instead. Windows still uses WinGet; NixOS is
      # nixpkgs anyway, so this only changes macOS.
      default = {
        # WHY: install Claude Code from the Homebrew cask on macOS; NixOS uses
        # the nixpkgs attr (temporarily sourced via the nixpkgs-next override).
        claude-code = "homebrew";
        # WHY: install OpenCode from the Homebrew formula on macOS; NixOS uses
        # the nixpkgs attr (temporarily sourced via the nixpkgs-next override).
        opencode = "homebrew";
        # WHY: no glaxnimate cask exists at all, so the gui category's Homebrew
        # route contributes nothing on macOS with no error. The macOS carrier is
        # the flake's darwin derivation of the KDE arm64 dmg.
        glaxnimate = "nixpkgs";
        pulseview = "nixpkgs";
        qtpass = "nixpkgs";
      };
      example = {
        "google-chrome" = "nixpkgs";
      };
      description = ''
        Per-package override map for entries in core/default.nix version of this module.
        Keys are Homebrew package names (for example "visual-studio-code").
      '';
    };
  };

  options.nucleus.macos.homebrew = {
    brews = lib.mkOption {
      type = lib.types.listOf lib.types.str;
      default = [ ];
      internal = true;
      description = "Core-generated Homebrew formula list for managed packages.";
    };

    casks = lib.mkOption {
      type = lib.types.listOf lib.types.str;
      default = [ ];
      internal = true;
      description = "Core-generated Homebrew cask list for managed packages.";
    };
  };

  options.nucleus.packages.enabled = lib.mkOption {
    type = lib.types.attrsOf lib.types.bool;
    default = { };
    internal = true;
    description = "Resolved per-host enable state for each managedPackages entry (current host).";
  };

  options.nucleus.windows = lib.mkOption {
    type = lib.types.submodule {
      options.wingetPackages = {
        packages = lib.mkOption {
          type = lib.types.listOf lib.types.str;
          default = [ ];
          internal = true;
          description = "WinGet package IDs enabled for the Windows host, derived from managedPackages entries carrying a `winget` id and resolving enabled for Windows.";
        };
      };
    };
    default = { };
    internal = true;
    description = "Windows-specific generated state derived from the shared package registry.";
  };

  config = lib.mkMerge [
    {
      # WHY mkDefault: the signature default is not honoured, because the module
      # system resolves every functionArgs entry through `config._module.args`.
      # The wrapper src/flake.nix passes via specialArgs still wins.
      _module.args.treefmtPackage = lib.mkDefault null;
    }

    (lib.optionalAttrs (options ? environment && options.environment ? systemPackages) {
      environment.systemPackages = sharedPackages;
    })

    (lib.optionalAttrs (options ? home && options.home ? packages) { home.packages = sharedPackages; })

    {
      assertions =
        map (packageName: {
          assertion = missingNixPackageAttrs == [ ];
          message = "core/default.nix: package '${packageName}' routes to nixpkgs but pkgs.${
            managedPackages.${packageName}.nixpkgs
          } is unavailable on this platform.";
        }) missingNixPackageAttrs
        ++ [
          {
            assertion = darwinUnavailableNixPackages == [ ];
            message = "core/default.nix: packages nixpkgs cannot provide on darwin need a darwin carrier: set platforms = [ \"linux\" ] if the package is genuinely Linux-only, otherwise give the entry a Homebrew block or a flake overlay build; unresolved: ${lib.strings.concatStringsSep ", " darwinUnavailableNixPackages}";
          }
        ];
    }

    (lib.mkIf pkgs.stdenv.hostPlatform.isDarwin {
      nucleus.macos.homebrew.brews = managedHomebrewBrews;
      nucleus.macos.homebrew.casks = managedHomebrewCasks;
    })

    {
      # Resolved enable state for the current host (consumed by editors.nix etc.).
      nucleus.packages.enabled = lib.listToAttrs (
        map (n: {
          name = n;
          value = managedPackageEnabledForHost currentHost n;
        }) managedPackageNames
      );

      # WHY: WinGet is orthogonal to the nix `platforms` field, which governs
      # darwin/linux provisioning only.
      nucleus.windows.wingetPackages.packages = builtins.sort (a: b: a < b) (
        builtins.map (n: managedPackages.${n}.winget) (
          builtins.filter (
            n: (managedPackages.${n}.winget or null) != null && managedPackageEnabledForHost "Windows" n
          ) managedPackageNames
        )
      );
    }
  ];
}
