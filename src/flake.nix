{
  description = "Nucleus - Unified Declarative System Configuration";

  inputs = {
    darwin = {
      url = "github:lnl7/nix-darwin";
      inputs.nixpkgs.follows = "nixpkgs";
    };
    hermes-agent = {
      url = "github:NousResearch/hermes-agent/v2026.9.24";
      inputs.nixpkgs.follows = "nixpkgs";
      # WHY: v2026.8.31 is the first release exposing homeManagerModules.default
      # (PR #84178). The `voice` dependency group is excluded in src/modules/hermes-agent.nix.
    };
    home-manager = {
      url = "github:nix-community/home-manager";
      inputs.nixpkgs.follows = "nixpkgs";
    };
    nix-vscode-extensions = {
      url = "github:nix-community/nix-vscode-extensions";
      inputs.nixpkgs.follows = "nixpkgs";
    };
    nixpkgs.url = "github:nixos/nixpkgs/nixos-unstable";
    nixpkgs-next = {
      url = "github:nixos/nixpkgs/nixos-unstable";
      # WHY: packages newer than the pinned nixpkgs, imported only through the
      # temporary override layer. Bumping the nixpkgs pin is what retires entries.
    };
    rust-overlay = {
      url = "github:oxalica/rust-overlay";
      inputs.nixpkgs.follows = "nixpkgs";
    };
    sops-nix = {
      url = "github:Mic92/sops-nix";
      inputs.nixpkgs.follows = "nixpkgs";
    };
    treefmt-nix = {
      url = "github:numtide/treefmt-nix";
      inputs.nixpkgs.follows = "nixpkgs";
    };
    nix-homebrew.url = "github:zhaofengli/nix-homebrew";
    nix-homebrew.inputs.brew-src.follows = "brew-src";
    brew-src = {
      url = "github:Homebrew/brew/7.0.13";
      flake = false;
    };
    homebrew-core = {
      url = "github:homebrew/homebrew-core";
      flake = false;
    };
    homebrew-cask = {
      url = "github:homebrew/homebrew-cask";
      flake = false;
    };
    openai-tools = {
      url = "github:openai/homebrew-tools";
      flake = false;
    };
    smudge-smudge = {
      url = "github:smudge/homebrew-smudge";
      flake = false;
    };
    mac-app-util = {
      url = "github:hraban/mac-app-util";
      inputs.nixpkgs.follows = "nixpkgs";
    };
    nixos-generators = {
      url = "github:nix-community/nixos-generators";
      inputs.nixpkgs.follows = "nixpkgs";
    };
  };

  outputs =
    {
      treefmt-nix,
      openai-tools,
      darwin,
      hermes-agent,
      home-manager,
      homebrew-cask,
      homebrew-core,
      nix-homebrew,
      nix-vscode-extensions,
      nixpkgs,
      nixpkgs-next,
      nixos-generators,
      rust-overlay,
      smudge-smudge,
      sops-nix,
      mac-app-util,
      ...
    }:
    let
      repoRoot = ../.;

      loadUserRegistry =
        hostName:
        import ./modules/lib/users-registry.nix {
          lib = nixpkgs.lib;
          inherit repoRoot hostName;
        };

      usersMacBook = loadUserRegistry "MacBook";
      usersNixOS = loadUserRegistry "NixOS";

      # WHY: the primary user is platform-independent, so any registry view works.
      users = usersMacBook;

      username = builtins.head (
        builtins.filter (name: users.${name}.isPrimary) (builtins.attrNames users)
      );

      mkHomeManagerUsers =
        hostName: userModulesPath: hostUsers:
        builtins.mapAttrs (name: user: {
          imports = [
            {
              _module.args = {
                inherit hostName;
                users = hostUsers;
                managedUser = user;
                managedUsername = name;
              };
            }
            userModulesPath
            sops-nix.homeManagerModules.sops
          ];
        }) hostUsers;

      systems = {
        linux = "x86_64-linux";
        mac = "aarch64-darwin";
      };

      nixpkgsOverrides = import ./modules/packages/nixpkgs-overrides.nix {
        inherit (nixpkgs) lib;
        nixpkgsNext = nixpkgs-next;
      };

      mkPkgs =
        system:
        import nixpkgs {
          inherit system;
          config.allowUnfree = true;
          # .NET 6 is EOL upstream; keep pinned for EIDE/runtime compatibility.
          config.permittedInsecurePackages = [ "dotnet-runtime-6.0.36" ];

          overlays = [
            nixpkgsOverrides.overlay
            (_final: prev: {
              # Nix sandbox; these deps are tested upstream.
              davs2 = prev.davs2.overrideAttrs (_: {
                doCheck = !prev.stdenv.hostPlatform.isDarwin;
              });
              kvazaar = prev.kvazaar.overrideAttrs (_: {
                doCheck = !prev.stdenv.hostPlatform.isDarwin;
              });
              lcevcdec = prev.lcevcdec.overrideAttrs (_: {
                doCheck = !prev.stdenv.hostPlatform.isDarwin;
              });
              mat2 = prev.mat2.overrideAttrs (_: {
                # pytest-check-hook registers pytestCheckPhase in preDistPhases,
                # not checkPhase, so doCheck has no effect. Disable it explicitly.
                dontUsePytestCheck = true;
              });
              openapv = prev.openapv.overrideAttrs (_: {
                doCheck = !prev.stdenv.hostPlatform.isDarwin;
              });
              openh264 = prev.openh264.overrideAttrs (_: {
                doCheck = !prev.stdenv.hostPlatform.isDarwin;
              });
              svt-av1 = prev.svt-av1.overrideAttrs (_: {
                doCheck = !prev.stdenv.hostPlatform.isDarwin;
              });
              uavs3d = prev.uavs3d.overrideAttrs (_: {
                doCheck = !prev.stdenv.hostPlatform.isDarwin;
              });
              vvenc = prev.vvenc.overrideAttrs (_: {
                doCheck = !prev.stdenv.hostPlatform.isDarwin;
              });
              xavs2 = prev.xavs2.overrideAttrs (_: {
                doCheck = !prev.stdenv.hostPlatform.isDarwin;
              });
              xeve = prev.xeve.overrideAttrs (_: {
                doCheck = !prev.stdenv.hostPlatform.isDarwin;
              });
              xevd = prev.xevd.overrideAttrs (_: {
                doCheck = !prev.stdenv.hostPlatform.isDarwin;
              });
              # WHY: ffmpeg-full has no aarch64-darwin binary cache entry, so it
              # builds locally and its checkPhase dominates runtime (multi-hour,
              # machine-saturating). Disable checks; codecs are retained. Linux
              # cached builds are unaffected (substituted before override runs).
              ffmpeg-full = prev.ffmpeg-full.overrideAttrs (_: {
                doCheck = false;
                doInstallCheck = false;
              });
            })
            (_final: prev: {
              equaliser = prev.stdenv.mkDerivation rec {
                pname = "equaliser";
                version = "1.3.3";

                sourceRoot = ".";

                nativeBuildInputs = [ prev.undmg ];

                src = prev.fetchurl {
                  url = "https://github.com/cvknage/equaliser/releases/download/v${version}/Equaliser-${version}.dmg";
                  hash = "sha256-L/W2Vw2DPkTzeHG2wciN7ORQYRN35dM5sHmnBTkzlLI=";
                };

                installPhase = ''
                  mkdir -p $out/Applications
                  cp -r *.app $out/Applications/
                '';

                meta = {
                  description = "System-wide parametric equaliser for Apple Silicon";
                  homepage = "https://github.com/cvknage/equaliser";
                  license = prev.lib.licenses.gpl3Only;
                  platforms = [ "aarch64-darwin" ];
                };
              };
            })
            (
              _final: prev:
              prev.lib.optionalAttrs prev.stdenv.hostPlatform.isDarwin {
                # WHY: nixpkgs' glaxnimate is Linux-only, so macOS takes the
                # KDE dmg. Its bundle is a native arm64 build, so the
                # derivation declares aarch64-darwin only; an x86_64-darwin
                # eval could not run the bundle it would fetch.
                glaxnimate = prev.stdenv.mkDerivation rec {
                  pname = "glaxnimate";
                  version = "0.6.0";

                  sourceRoot = ".";

                  nativeBuildInputs = [ prev.undmg ];

                  # WHY: download.kde.org answers with a Mirrorbits redirect to
                  # geo mirrors outside *.kde.org, which the srt proxy allowlist
                  # refuses (403 X-Proxy-Error: blocked-by-allowlist), so the
                  # URL pins a *.kde.org mirror that serves the file directly.
                  src = prev.fetchurl {
                    url = "https://sakura-osaka.mirrors.kde.org/kde/ftp/stable/glaxnimate/${version}/macOS/glaxnimate-${version}-arm64.dmg";
                    hash = "sha256-X3aNoON6y5Sl84QaGXFfmeEhZG/Zg/+gCktnW/6pvXU=";
                  };

                  # WHY: the dmg payload puts the real bundle beside an
                  # `Applications` symlink to the host's /Applications, and a
                  # `cp -r *` over the payload root follows it and drags that
                  # tree in. `find` does not follow symlinks and `-type d`
                  # excludes the link itself, so only the real bundle is
                  # collected. The guard below exists because `find` matches
                  # nothing successfully, where a glob would fail loudly.
                  installPhase = ''
                    mkdir -p $out/Applications
                    find . -maxdepth 2 -name '*.app' -type d -exec cp -r {} $out/Applications/ \;
                    test -n "$(ls -A $out/Applications)" || {
                      echo "glaxnimate: no .app bundle collected" >&2
                      exit 1
                    }
                  '';

                  meta = {
                    description = "Animated vector graphics editor";
                    homepage = "https://glaxnimate.org/";
                    license = with prev.lib.licenses; [
                      bsd2
                      cc-by-sa-40
                      cc0
                      gpl2Plus
                      gpl3Plus
                      unicodeTOU
                    ];
                    platforms = [ "aarch64-darwin" ];
                  };
                };
              }
            )
            (_final: prev: {
              # WHY no strip: a PyInstaller bundle carries its Python data past the
              # Mach-O section boundaries, so stripping drops the appended PKG.
              camillagui-backend = prev.stdenv.mkDerivation rec {
                pname = "camillagui-backend";
                version = "4.1.0";

                src =
                  if prev.stdenv.hostPlatform.isDarwin then
                    if prev.stdenv.hostPlatform.isAarch64 then
                      prev.fetchurl {
                        url = "https://github.com/HEnquist/camillagui-backend/releases/download/v${version}/bundle_macos_aarch64.tar.gz";
                        hash = "sha256-CdoLZUrvqhyYPwIIUk2av3aOihOuRnDWm8ZcF/1LT2M=";
                      }
                    else
                      prev.fetchurl {
                        url = "https://github.com/HEnquist/camillagui-backend/releases/download/v${version}/bundle_macos_intel.tar.gz";
                        hash = "sha256-RUDHi8Bbhpdydr6lGI+TCNTMqtlUyoJgtH0rG2x01kE=";
                      }
                  else if prev.stdenv.hostPlatform.isAarch64 then
                    prev.fetchurl {
                      url = "https://github.com/HEnquist/camillagui-backend/releases/download/v${version}/bundle_linux_aarch64.tar.gz";
                      hash = "sha256-mlQVtE3aWEePGN6f1XLt8JL2Wf1eRcvoCG/1ZI3Aidc=";
                    }
                  else if prev.stdenv.hostPlatform.isWindows then
                    prev.fetchurl {
                      url = "https://github.com/HEnquist/camillagui-backend/releases/download/v${version}/bundle_windows_amd64.zip";
                      hash = "sha256-rIyV8gLRy2dPLx+bfNdP8UQyIZOnw7dOyAIZXqEjEuo=";
                    }
                  else
                    prev.fetchurl {
                      url = "https://github.com/HEnquist/camillagui-backend/releases/download/v${version}/bundle_linux_amd64.tar.gz";
                      hash = "sha256-hv083ldQOPMS7ee60JENxeRrl0yvwEjCYRXsPLn1R5I=";
                    };

                sourceRoot = "camillagui_backend";
                dontStrip = true;
                dontPatchELF = true;

                installPhase =
                  if prev.stdenv.hostPlatform.isWindows then
                    ''
                      mkdir -p $out/libexec/camillagui-backend $out/bin
                      cp -r * $out/libexec/camillagui-backend/
                      # Windows needs no bin symlink: the setup script references libexec directly.
                    ''
                  else
                    ''
                      mkdir -p $out/libexec/camillagui-backend $out/bin
                      cp -r * $out/libexec/camillagui-backend/
                      ln -s $out/libexec/camillagui-backend/camillagui_backend $out/bin/camillagui-backend
                    '';

                meta = {
                  description = "Web GUI for CamillaDSP";
                  homepage = "https://github.com/HEnquist/camillagui-backend";
                  license = prev.lib.licenses.mit;
                  platforms = [
                    "x86_64-linux"
                    "aarch64-linux"
                    "x86_64-darwin"
                    "aarch64-darwin"
                    "x86_64-cygwin"
                    "x86_64-windows"
                  ];
                };
              };
            })
            (
              _final: prev:
              prev.lib.optionalAttrs prev.stdenv.hostPlatform.isDarwin {
                # WHY: tarballs extract to a RimSort.app/ bundle, which Spotlight and
                # launch services only discover under $out/Applications.
                rimsort = prev.stdenv.mkDerivation rec {
                  pname = "rimsort";
                  version = "1.12.0";

                  src =
                    if prev.stdenv.hostPlatform.isAarch64 then
                      prev.fetchurl {
                        url = "https://github.com/RimSort/RimSort/releases/download/v${version}/RimSort-v${version}-Darwin_arm64.tar.gz";
                        hash = "sha256-O7rJULzSvzaoO6sfSTYF4EQhBsvcmm86+UsKR6luMfM=";
                      }
                    else
                      prev.fetchurl {
                        url = "https://github.com/RimSort/RimSort/releases/download/v${version}/RimSort-v${version}-Darwin_x86_64.tar.gz";
                        hash = "sha256-QlMupXTqSgV084ZA3IrX7bM+Sv96PTxnJUICW/kSwvk=";
                      };

                  sourceRoot = ".";

                  installPhase = ''
                    mkdir -p $out/Applications
                    cp -r RimSort.app $out/Applications/
                  '';

                  meta = {
                    description = "RimWorld mod manager for sorting, filtering, and managing mod load order";
                    homepage = "https://github.com/RimSort/RimSort";
                    license = prev.lib.licenses.gpl3Only;
                    platforms = [
                      "aarch64-darwin"
                      "x86_64-darwin"
                    ];
                  };
                };
              }
            )
            (
              _final: prev:
              prev.lib.optionalAttrs prev.stdenv.hostPlatform.isDarwin {
                # WHY: nixpkgs ships only the Linux variant, and RimSort needs the
                # native binary at steamcmd_install_path without a runtime download.
                steamcmd = prev.stdenv.mkDerivation rec {
                  pname = "steamcmd";
                  version = "20180104";

                  src = prev.fetchurl {
                    url = "https://steamcdn-a.akamaihd.net/client/installer/steamcmd_osx.tar.gz";
                    hash = "sha256-jswXyJiOWsrcx45jHEhJD3YVDy36ps+Ne0tnsJe9dTs=";
                  };

                  # WHY: the tarball extracts flat, so unpackPhase must not search for a directory.
                  preUnpack = ''
                    mkdir $name
                    cd $name
                    sourceRoot=.
                  '';

                  dontBuild = true;

                  installPhase = ''
                    mkdir -p $out/share/steamcmd
                    find . -type f -exec install -Dm 755 "{}" "$out/share/steamcmd/{}" \;
                  '';

                  meta = {
                    description = "Steam command-line tools";
                    homepage = "https://developer.valvesoftware.com/wiki/SteamCMD";
                    license = prev.lib.licenses.unfreeRedistributable;
                    platforms = [
                      "aarch64-darwin"
                      "x86_64-darwin"
                    ];
                  };
                };
              }
            )
            (_final: prev: {
              # WHY: Windows takes the GitHub release binary, which is on neither
              # WinGet nor Scoop.
              camilladsp = prev.stdenv.mkDerivation rec {
                pname = "camilladsp";
                version = "4.1.3";
                # WHY: the tarball is a single flat file, so unpackPhase must not search for a directory.
                sourceRoot = ".";

                src =
                  if prev.stdenv.hostPlatform.isDarwin then
                    if prev.stdenv.hostPlatform.isAarch64 then
                      prev.fetchurl {
                        url = "https://github.com/HEnquist/camilladsp/releases/download/v${version}/camilladsp-macos-aarch64.tar.gz";
                        hash = "sha256-cGKKx7ZvZ9oEUi6QQNSEwsvWHpN50ifFlfRtxhNVvvg=";
                      }
                    else
                      prev.fetchurl {
                        url = "https://github.com/HEnquist/camilladsp/releases/download/v${version}/camilladsp-macos-amd64.tar.gz";
                        hash = "sha256-tm/1/QNjRDQOEORgYOrweh+0W1wJL7pG8RZFdVAIVWQ=";
                      }
                  else if prev.stdenv.hostPlatform.isWindows then
                    prev.fetchurl {
                      url = "https://github.com/HEnquist/camilladsp/releases/download/v${version}/camilladsp-windows-amd64.zip";
                      hash = "sha256-2UneWsX8Eygt1HFV4KxnCHwJ3YS698fVaGFr/G5D0ZA=";
                    }
                  else
                    prev.fetchurl {
                      url = "https://github.com/HEnquist/camilladsp/releases/download/v${version}/camilladsp-linux-amd64.tar.gz";
                      hash = "sha256-VfXsLtgPzHmlQ2cvn4ms5FV9KQ2AWE7zHuBEIRG9CxE=";
                    };

                dontBuild = true;
                dontStrip = true;
                dontPatchELF = true;

                installPhase =
                  if prev.stdenv.hostPlatform.isWindows then
                    ''
                      mkdir -p $out/bin
                      cp camilladsp.exe $out/bin/
                    ''
                  else
                    ''
                      mkdir -p $out/bin
                      find . -type f -executable -exec install -Dm 755 "{}" "$out/bin/{}" \;
                    '';

                meta = {
                  description = "Cross-platform audio processing engine";
                  homepage = "https://github.com/HEnquist/camilladsp";
                  license = prev.lib.licenses.mit;
                  platforms = [
                    "x86_64-linux"
                    "aarch64-linux"
                    "x86_64-darwin"
                    "aarch64-darwin"
                    "x86_64-windows"
                  ];
                };
              };

              # WHY: pinned upstream release binary; not in nixpkgs as CLI. The v0.5.6
              # assets are single executables (no archive) and x86_64-linux ships only a
              # musl binary.
              deep-filter = prev.stdenv.mkDerivation rec {
                pname = "deep-filter";
                version = "0.5.6";

                src =
                  if prev.stdenv.hostPlatform.isDarwin then
                    if prev.stdenv.hostPlatform.isAarch64 then
                      prev.fetchurl {
                        url = "https://github.com/Rikorose/DeepFilterNet/releases/download/v${version}/deep-filter-${version}-aarch64-apple-darwin";
                        hash = "sha256-RgHn9OTAPlmkxbUAAhbvOt0+gIeZz8zZXhToPqRhEIE=";
                      }
                    else
                      prev.fetchurl {
                        url = "https://github.com/Rikorose/DeepFilterNet/releases/download/v${version}/deep-filter-${version}-x86_64-apple-darwin";
                        hash = "sha256-076EADrLfCPnOK1/cKFY7HeajSM6guf6PnF9ES61tQ8=";
                      }
                  else if prev.stdenv.hostPlatform.isAarch64 then
                    prev.fetchurl {
                      url = "https://github.com/Rikorose/DeepFilterNet/releases/download/v${version}/deep-filter-${version}-aarch64-unknown-linux-gnu";
                      hash = "sha256-FOAqHAAo88oL34O2KzM25WugVWiU7ylalehXPwZVcWY=";
                    }
                  else
                    prev.fetchurl {
                      url = "https://github.com/Rikorose/DeepFilterNet/releases/download/v${version}/deep-filter-${version}-x86_64-unknown-linux-musl";
                      hash = "sha256-cHdeJR7uRMDyRRoegzMmz4vLvjBNPnzRKFHm/Ocu99o=";
                    };

                dontUnpack = true;
                dontBuild = true;
                dontStrip = true;
                dontPatchELF = true;

                installPhase = ''
                  runHook preInstall
                  install -Dm755 "$src" "$out/bin/deep-filter"
                  runHook postInstall
                '';

                meta = {
                  description = "DeepFilterNet noise suppression CLI";
                  homepage = "https://github.com/Rikorose/DeepFilterNet";
                  license = with prev.lib.licenses; [
                    asl20
                    mit
                  ];
                  platforms = [
                    "x86_64-linux"
                    "aarch64-linux"
                    "x86_64-darwin"
                    "aarch64-darwin"
                  ];
                  mainProgram = "deep-filter";
                };
              };
            })
            (
              _final: prev:
              let
                # WHY: pinned to 2.5.x so PQC/Kyber subkeys decrypt. The nixpkgs
                # patch stack is dropped because it targets the 2.4 branch only.
                gnupg25 = prev.callPackage "${nixpkgs}/pkgs/tools/security/gnupg/24.nix" {
                  enableMinimal = false;
                  guiSupport = prev.stdenv.hostPlatform.isDarwin;
                  pinentry = if prev.stdenv.hostPlatform.isDarwin then prev.pinentry_mac else prev.pinentry-gtk2;
                  withPcsc = true;
                  withTpm2Tss = !prev.stdenv.hostPlatform.isDarwin;
                };

                gnupg25_pinned = gnupg25.overrideAttrs (_old: rec {
                  version = "2.5.19";
                  src = prev.fetchurl {
                    url = "mirror://gnupg/gnupg/gnupg-${version}.tar.bz2";
                    hash = "sha256-ciqopCbdm0Tg0ZS3O/7jo+YX1lZ0zU0dBi5t8p8XiMY=";
                  };

                  doCheck = false;
                  patches = [ ];
                  postPatch = "";
                  env.NIX_CFLAGS_COMPILE = prev.lib.optionalString prev.stdenv.hostPlatform.isDarwin "-Wno-implicit-function-declaration -D_DARWIN_C_SOURCE";
                });
              in
              {
                gnupg = gnupg25_pinned;
                gnupg24 = gnupg25_pinned;
              }
            )
            # WHY: upstream Seatbelt profiles allow only POSIX IPC, so PyInstaller
            # bootloaders die at startup on denied semctl(SETVAL). Remove once the
            # emitted profile carries the System V semaphore allow.
            (_final: prev: {
              sandbox-runtime = prev.sandbox-runtime.overrideAttrs (old: {
                postInstall = (old.postInstall or "") + ''
                  substituteInPlace \
                    $out/lib/node_modules/@anthropic-ai/sandbox-runtime/dist/sandbox/macos-sandbox-utils.js \
                    --replace-fail "'(allow ipc-posix-sem)'" \
                    "'(allow ipc-posix-sem)','(allow ipc-sysv-sem)'"
                '';
              });
            })
            # WHY: the upstream Nix module's default package resolves through pkgs.
            hermes-agent.overlays.default
            # Exposed via pkgs so modules use it without importing from flake.nix.
            (final: _prev: { writeNucleusShellApplication = writeNucleusShellApplication final; })
          ];
        };

      pkgsLinux = mkPkgs systems.linux;
      pkgsMac = mkPkgs systems.mac;

      # WHY separate from mkPkgs: rust-overlay must not affect system or HM evals.
      mkDevPkgs =
        system:
        import nixpkgs {
          inherit system;
          config.allowUnfree = true;
          overlays = [
            nixpkgsOverrides.overlay
            (import rust-overlay)
          ];
        };
      pkgsDevLinux = mkDevPkgs systems.linux;
      pkgsDevMac = mkDevPkgs systems.mac;

      # WHY nix-vscode-extensions: those extensions are not packaged in nixpkgs.
      vsCodeMarketplaceMac = nix-vscode-extensions.extensions.${systems.mac}.vscode-marketplace;
      vsCodeMarketplaceLinux = nix-vscode-extensions.extensions.${systems.linux}.vscode-marketplace;

      # App launcher builder: `$out/bin/nucleus-${name}` runs one command line
      # with the Python packages it names at `$out/src`. It is the only builder
      # that produces a nucleus executable, so a call site cannot build an app
      # that then runs nothing, and it never composes a program of its own: the
      # body is one `exec` line, the form a Nautilus or Automator payload needs
      # because those launch a file rather than an argv.
      writeNucleusShellApplication =
        pkgs:
        {
          name,
          runtimeInputs ? [ ],
          extraEnv ? { },
          text,
          pythonModules ? [ ],
        }:
        let
          inherit (pkgs) lib;
          thisScriptTree = pkgs.callPackage ./modules/lib/script-tree.nix { inherit pythonModules; };
        in
        pkgs.runCommand "${name}-nucleus-app"
          {
            strictDeps = true; # hermetic build
          }
          ''
            mkdir -p "$out/bin"

            # WHY: every call site gets the same $out/src, so a launcher that
            # resolves its packages from there behaves identically from the store.
            ln -s ${thisScriptTree}/src "$out/src"

            # Inlined body, so it inherits the strict mode set above (no exec boundary).
            cat > "$out/bin/nucleus-${name}" << 'WRAPPER'
            #!${pkgs.runtimeShell}
            set -euo pipefail
            ${
              # WHY conditional: makeBinPath of an empty list is "", and an empty
              # PATH element makes the shell search the working directory.
              lib.optionalString (runtimeInputs != [ ]) ''export PATH="${lib.makeBinPath runtimeInputs}:$PATH"''
            }
            ${
              let
                envExports = lib.mapAttrsToList (k: v: "export ${k}=${lib.escapeShellArg v}") extraEnv;
              in
              if envExports == [ ] then "" else lib.concatStringsSep "\n" envExports + "\n"
            }${text}
            WRAPPER
            chmod +x "$out/bin/nucleus-${name}"
          '';

      # WHY: apps derives from the single mkNucleusApps registration, so PATH,
      # `nix run`, and `packages` cannot drift apart. Key is the short name.
      mkNucleusAppsAsFlakeApps =
        apps:
        nixpkgs.lib.mapAttrs' (
          name: pkg:
          let
            short = nixpkgs.lib.removePrefix "nucleus-" name;
          in
          nixpkgs.lib.nameValuePair short {
            type = "app";
            program = "${pkg}/bin/${name}";
          }
        ) apps;

      mkTreefmtWrapper = _system: pkgs: treefmt-nix.lib.mkWrapper pkgs ./treefmt.nix;

      # The env file is the single declaration of bootstrap membership. Both
      # families below are derived from its ordered keys, split at the section
      # markers; neither family carries a hand-maintained tool list.
      bootstrapEnvLines = builtins.split "\n" (builtins.readFile ../scripts/bootstrap.env);
      bootstrapPosixProvisionMarker = "# --- PROVISION: POSIX -----------------------------------------------------";
      bootstrapPosixCheckMarker = "# --- CHECK-ONLY: POSIX ----------------------------------------------------";
      bootstrapWindowsProvisionMarker = "# --- PROVISION: WINDOWS ---------------------------------------------------";
      bootstrapWindowsCheckMarker = "# --- CHECK-ONLY: WINDOWS --------------------------------------------------";
      bootstrapKeyLine =
        line:
        builtins.isString line
        && nixpkgs.lib.strings.hasPrefix "NUCLEUS_" line
        && builtins.match "NUCLEUS_[A-Z0-9_]+=.*" line != null;
      bootstrapKeyName = line: builtins.head (nixpkgs.lib.strings.splitString "=" line);
      bootstrapEnvValues = builtins.listToAttrs (
        builtins.filter (entry: entry != null) (
          map (
            line:
            if bootstrapKeyLine line then
              {
                name = bootstrapKeyName line;
                value = nixpkgs.lib.strings.concatStringsSep "=" (
                  builtins.tail (nixpkgs.lib.strings.splitString "=" line)
                );
              }
            else
              null
          ) bootstrapEnvLines
        )
      );
      bootstrapSections =
        builtins.foldl'
          (
            state: line:
            if line == bootstrapPosixProvisionMarker then
              state // { section = "posixProvision"; }
            else if line == bootstrapPosixCheckMarker then
              state // { section = "posixCheck"; }
            else if line == bootstrapWindowsProvisionMarker then
              state // { section = "windowsProvision"; }
            else if line == bootstrapWindowsCheckMarker then
              state // { section = "windowsCheck"; }
            else if state.section == null || !(bootstrapKeyLine line) then
              state
            else
              state // { ${state.section} = state.${state.section} ++ [ (bootstrapKeyName line) ]; }
          )
          {
            section = null;
            posixProvision = [ ];
            posixCheck = [ ];
            windowsProvision = [ ];
            windowsCheck = [ ];
          }
          bootstrapEnvLines;
      bootstrapToolFromKey =
        key:
        nixpkgs.lib.strings.toLower (
          builtins.replaceStrings [ "_" ] [ "-" ] (
            builtins.foldl' (name: suffix: nixpkgs.lib.strings.removeSuffix suffix name)
              (nixpkgs.lib.strings.removePrefix "NUCLEUS_" key)
              [
                "_INSTALLER_DATE"
                "_INSTALLER_SHA256"
                "_INSTALLER_URL"
                "_VERSION"
                "_SCOPE"
                "_SHA256"
                "_URL"
              ]
          )
        );
      bootstrapUnique = builtins.foldl' (
        acc: tool: if builtins.elem tool acc then acc else acc ++ [ tool ]
      ) [ ];
      bootstrapSectionTools =
        section: bootstrapUnique (map bootstrapToolFromKey bootstrapSections.${section});
      bootstrapToolScope =
        tool:
        let
          key = "NUCLEUS_${builtins.replaceStrings [ "-" ] [ "_" ] (nixpkgs.lib.strings.toUpper tool)}_SCOPE";
        in
        if builtins.hasAttr key bootstrapEnvValues then builtins.getAttr key bootstrapEnvValues else null;
      bootstrapFamilySection =
        family: section:
        let
          familyPrefix = if family == "windows" then "windows" else "posix";
          sectionSuffix = if section == "check" then "Check" else "Provision";
        in
        "${familyPrefix}${sectionSuffix}";
      bootstrapToolsForPlatform =
        section: platform:
        let
          family = if platform == "windows" then "windows" else "posix";
        in
        builtins.filter (
          tool:
          tool != "nix"
          && (
            let
              scope = bootstrapToolScope tool;
            in
            scope == null || scope == platform
          )
        ) (bootstrapSectionTools (bootstrapFamilySection family section));
      # WHY yq is the go implementation in nixpkgs; other tools keep their
      # env-file name as the attr name.
      bootstrapNixpkgsAttr = tool: if tool == "yq" then "yq-go" else tool;
      bootstrapToolPath =
        system: pkgs: tool:
        if tool == "treefmt" then mkTreefmtWrapper system pkgs else pkgs.${bootstrapNixpkgsAttr tool};

      # Single registration surface for every nucleus-* command.
      mkNucleusApps =
        pkgs: treefmtWrapper:
        let
          nucleusApp = args: writeNucleusShellApplication pkgs args;
          # WHY: one managed Python env for the check, test, and utility runtimes
          # (step 10/camilladsp heartbeat, harness merge-models, heartbeat suite
          # fixtures, and writing-lint) so no step guesses a package subset.
          pythonEnv = import ./modules/lib/python-env.nix { inherit pkgs; };
          # WHY: nucleus-gc needs the domain list without importing preference-gc.nix.
          managedPrefDomains = import ./platforms/macOS/modules/preference-gc.nix { };
          # WHY a named binding: the apply preflight and the script test suites
          # run shell scripts that print through this command, an app exposes
          # only the runtimeInputs it names, and a `nix run` host has no profile
          # command to fall back to.
          nucleusUtils = nucleusApp {
            name = "utils";
            # WHY: one binary, one command tree. The wrapper puts src/ on sys.path
            # and calls the command module directly: the store carries no
            # installed-distribution metadata for the entry-point lookup.
            # WHY the extras: `nucleus_utils` imports its harness helpers,
            # those import `nucleus_svc` on every `nucleus-utils` call, and each
            # package's `__init__` imports its command module, so a store tree
            # without them cannot even import the entry point.
            pythonModules = [
              "nucleus"
              "nucleus_cloud"
              "nucleus_logs"
              # WHY nucleus_macos: shell startup runs the macOS iCloud hooks
              # from nucleus_macos.icloud_hooks.
              "nucleus_macos"
              "nucleus_svc"
              "nucleus_utils"
              "nucleus_windows"
            ];
            text = ''
              exec ${pythonEnv}/bin/python -c 'import sys; sys.path.insert(0, sys.argv[1]); from nucleus import Invocation; from nucleus_utils import main; raise SystemExit(main(Invocation("utils", tuple(sys.argv[2:]), frozenset(), {})))' ${placeholder "out"}/src "$@"
            '';
            runtimeInputs = [
              # WHY file: optimize-pdf --pdf-only probes the MIME type, which is
              # the only filter a Nautilus selection can get.
              pkgs.file
              pkgs.ghostscript
              pkgs.perlPackages.ImageExifTool
              pythonEnv
            ];
          };
        in
        {
          nucleus-apply = nucleusApp {
            name = "apply";
            # Windows entry point: src/nucleus_windows/entry.py, whose status
            # hands over to this app.
            # WHY the direct module call: a store tree carries no installed
            # distribution metadata for the entry-point lookup.
            pythonModules = [
              "nucleus"
              "nucleus_apply"
              # WHY nucleus_cloud: nucleus_svc.daemons imports nucleus_cloud.main
              # when nucleus_svc.cli loads.
              "nucleus_cloud"
              # WHY nucleus_integrations: activation.postActivation reaches it
              # through nucleus_macos.menu_bar and nucleus_macos.app_autostart,
              # which import nucleus_integrations.menu_bar and
              # nucleus_integrations.autostart.
              "nucleus_integrations"
              # WHY nucleus_logs: the log health check rotates through the one
              # rotation owner, so apply and nucleus-logs cannot disagree about
              # an archive name.
              "nucleus_logs"
              # WHY nucleus_macos: activation.postActivation imports the macOS
              # activation step modules in process, so the store tree must carry
              # nucleus_macos.
              "nucleus_macos"
              # WHY nucleus_svc: the apply gates and CA trust import nucleus_svc,
              # and nucleus_utils.harness imports its console and context modules.
              "nucleus_svc"
              # WHY nucleus_utils: extraActivation converges the toolchain links
              # through nucleus_utils.configs, and importing the package runs its
              # cli imports too.
              "nucleus_utils"
              # WHY nucleus_windows: post-apply converges Jellyfin through the
              # shared jellyfin_accounts and jellyfin_libraries modules.
              "nucleus_windows"
            ];
            text = ''
              exec ${pythonEnv}/bin/python -c 'import sys; sys.path.insert(0, sys.argv[1]); from nucleus import Invocation; from nucleus_apply import main; raise SystemExit(main(Invocation("apply", tuple(sys.argv[2:]), frozenset(), {})))' ${placeholder "out"}/src "$@"
            '';
            runtimeInputs = [
              pkgs.curl
              pkgs.gawk
              pkgs.git
              pkgs.jq
              # WHY: the prek hook install runs in process, and the child it
              # starts is the only tool the apply needs from here.
              pkgs.openssh
              pkgs.prek
              pkgs.sops
              pkgs.ssh-to-age
            ];
          };
          nucleus-ai = nucleusApp {
            name = "ai";
            # WHY the direct module call: a store tree carries no installed
            # distribution metadata for the entry-point lookup.
            pythonModules = [
              "nucleus"
              "nucleus_ai"
            ];
            text = ''
              exec ${pythonEnv}/bin/python -c 'import sys; sys.path.insert(0, sys.argv[1]); from nucleus import Invocation; from nucleus_ai import main; raise SystemExit(main(Invocation("ai", tuple(sys.argv[2:]), frozenset(), {})))' ${placeholder "out"}/src "$@"
            '';
          };
          nucleus-bootstrap = nucleusApp {
            name = "bootstrap";
            # Windows twin: scripts/bootstrap.ps1.
            # WHY the direct module call: a store tree carries no installed
            # distribution metadata for the entry-point lookup.
            pythonModules = [
              "nucleus"
              # WHY nucleus_apply: the apply handoff's driver imports
              # nucleus_windows.entry, which imports nucleus_apply.main and
              # nucleus_windows.apply imports nucleus_apply.history.
              "nucleus_apply"
              "nucleus_bootstrap"
              # WHY nucleus_cloud: nucleus_svc.daemons imports nucleus_cloud.main
              # when nucleus_svc.cli loads through the apply closure.
              "nucleus_cloud"
              # WHY nucleus_integrations: nucleus_windows.service_entries imports
              # nucleus_integrations.menu_bar and autostart.
              "nucleus_integrations"
              # WHY nucleus_logs: nucleus_apply.activation imports nucleus_logs
              # to rotate log state during the apply.
              "nucleus_logs"
              # WHY nucleus_macos: nucleus_apply.activation imports the macOS
              # activation step modules when the apply package loads.
              "nucleus_macos"
              # WHY nucleus_packages: nucleus_bootstrap.posix imports
              # nucleus_packages.pwsh_module for the PowerShell-module step.
              "nucleus_packages"
              # WHY nucleus_svc: nucleus_apply.cli imports nucleus_svc.caddy_trust,
              # and nucleus_windows.service_entries imports nucleus_svc.health_records.
              "nucleus_svc"
              # WHY nucleus_utils: nucleus_apply.activation imports
              # nucleus_utils.configs and editors.
              "nucleus_utils"
              # WHY nucleus_windows: nucleus_bootstrap.windows imports
              # nucleus_windows.pwsh_module_removal and setup_harness_python, and
              # its apply driver spawns nucleus_windows.entry.
              "nucleus_windows"
            ];
            text = ''
              exec ${pythonEnv}/bin/python -c 'import sys; sys.path.insert(0, sys.argv[1]); from nucleus import Invocation; from nucleus_bootstrap import main; raise SystemExit(main(Invocation("bootstrap", tuple(sys.argv[2:]), frozenset(), {})))' ${placeholder "out"}/src "$@"
            '';
            runtimeInputs = [ pkgs.curl ];
          };
          # WHY: every workload daemon now lives in nucleus-svc, so the
          # heartbeat is a `daemon` verb rather than an app of its own. The two
          # retired PowerShell payloads were the last host-specific twin.
          nucleus-check = nucleusApp {
            name = "check";
            # WHY: same dispatch as the utils entry, for the same reason: a store
            # tree carries no installed-distribution metadata for the entry-point
            # lookup, so the wrapper calls the module directly.
            pythonModules = [
              "nucleus"
              "nucleus_check"
            ];
            text = ''
              exec ${pythonEnv}/bin/python -c 'import sys; sys.path.insert(0, sys.argv[1]); from nucleus import Invocation; from nucleus_check import main; raise SystemExit(main(Invocation("check", tuple(sys.argv[2:]), frozenset(), {})))' ${placeholder "out"}/src "$@"
            '';
            runtimeInputs = [
              pkgs.actionlint
              pkgs.bash
              pkgs.bun
              pkgs.git
              pkgs.jq
              pkgs.nixf
              pkgs.packer
              pkgs.pinact
              pkgs.powershell
              pkgs.check-jsonschema
              pythonEnv
              pkgs.shfmt
              pkgs.taplo
              treefmtWrapper
              # WHY: the Python lint and type check steps run through uv.
              pkgs.uv
              pkgs.yamllint
              pkgs.yq-go
              pkgs.zizmor
            ];
          };
          nucleus-cloud = nucleusApp {
            name = "cloud";
            # WHY the direct module call: a store tree carries no installed-
            # distribution metadata for the entry-point lookup.
            pythonModules = [
              "nucleus"
              "nucleus_cloud"
            ];
            text = ''
              exec ${pythonEnv}/bin/python -c 'import sys; sys.path.insert(0, sys.argv[1]); from nucleus import Invocation; from nucleus_cloud import main; raise SystemExit(main(Invocation("cloud", tuple(sys.argv[2:]), frozenset(), {})))' ${placeholder "out"}/src "$@"
            '';
            runtimeInputs = [
              pkgs.git
              pkgs.jq
              pkgs.rclone
            ];
          };
          nucleus-config = nucleusApp {
            name = "config";
            # WHY the direct module call: a store tree carries no installed
            # distribution metadata for the entry-point lookup.
            pythonModules = [
              "nucleus"
              "nucleus_config"
            ];
            text = ''
              exec ${pythonEnv}/bin/python -c 'import sys; sys.path.insert(0, sys.argv[1]); from nucleus import Invocation; from nucleus_config import main; raise SystemExit(main(Invocation("config", tuple(sys.argv[2:]), frozenset(), {})))' ${placeholder "out"}/src "$@"
            '';
          };
          nucleus-utils = nucleusUtils;
          nucleus-gc = nucleusApp {
            name = "gc";
            # WHY the direct module call: a store tree carries no installed
            # distribution metadata for the entry-point lookup.
            pythonModules = [
              "nucleus"
              "nucleus_gc"
              # WHY nucleus_macos: the gc cli runs purge_preferences and
              # services_menu through the macOS package.
              "nucleus_macos"
            ];
            text = ''
              exec ${pythonEnv}/bin/python -c 'import sys; sys.path.insert(0, sys.argv[1]); from nucleus import Invocation; from nucleus_gc import main; raise SystemExit(main(Invocation("gc", tuple(sys.argv[2:]), frozenset(), {})))' ${placeholder "out"}/src "$@"
            '';
            # coreutils supplies du for the graveyard report; git drives the
            # cache sweep; jq and gnugrep serve the delegated vm/logs/ai scripts.
            runtimeInputs = [
              pkgs.coreutils
              pkgs.git
              pkgs.gnugrep
              pkgs.home-manager
              pkgs.jq
            ];
            extraEnv = {
              MANAGED_PREF_DOMAINS = builtins.concatStringsSep " " managedPrefDomains.resetUserPreferenceDomains;
            };
          };
          nucleus-packages = nucleusApp {
            name = "packages";
            # WHY the direct module call: a store tree carries no installed
            # distribution metadata for the entry-point lookup.
            pythonModules = [
              "nucleus"
              "nucleus_packages"
            ];
            text = ''
              exec ${pythonEnv}/bin/python -c 'import sys; sys.path.insert(0, sys.argv[1]); from nucleus_packages import main; raise SystemExit(main(tuple(sys.argv[2:])))' ${placeholder "out"}/src "$@"
            '';
            # The verbs install toolchains, so they need the managers and the
            # binaries they verify against on PATH.
            runtimeInputs = [
              pkgs.coreutils
              pkgs.curl
              pkgs.gawk
              pkgs.gnugrep
              pkgs.jq
              pkgs.uv
            ];
          };
          nucleus-logs = nucleusApp {
            name = "logs";
            # WHY the direct module call: a store tree carries no installed
            # distribution metadata for the entry-point lookup.
            pythonModules = [
              "nucleus"
              "nucleus_logs"
            ];
            text = ''
              exec ${pythonEnv}/bin/python -c 'import sys; sys.path.insert(0, sys.argv[1]); from nucleus import Invocation; from nucleus_logs import main; raise SystemExit(main(Invocation("logs", tuple(sys.argv[2:]), frozenset(), {})))' ${placeholder "out"}/src "$@"
            '';
            # gzip writes and reads the rotated archives.
            runtimeInputs = [ pkgs.gzip ];
          };
          nucleus-svc = nucleusApp {
            name = "svc";
            # WHY the direct module call: a store tree carries no installed-
            # distribution metadata for the entry-point lookup.
            pythonModules = [
              "nucleus"
              "nucleus_cloud"
              "nucleus_svc"
              # WHY nucleus_windows: `nucleus_svc.cli` imports the Windows host
              # services, so a store tree that omits it cannot import the package.
              "nucleus_windows"
            ];
            text = ''
              exec ${pythonEnv}/bin/python -c 'import sys; sys.path.insert(0, sys.argv[1]); from nucleus import Invocation; from nucleus_svc import main; raise SystemExit(main(Invocation("svc", tuple(sys.argv[2:]), frozenset(), {})))' ${placeholder "out"}/src "$@"
            '';
            # The daemon verbs name their vendor binary from this PATH.
            # WHY alsa-utils and the Linux guard: `aplay -l` is the heartbeat's
            # only device source, and alsa-utils does not exist on darwin.
            runtimeInputs = [
              pkgs.camilladsp
              pkgs.jq
              pkgs.litellm
              pkgs.rclone
            ]
            ++ pkgs.lib.optionals pkgs.stdenv.hostPlatform.isLinux [ pkgs.alsa-utils ];
          };
          nucleus-test = nucleusApp {
            name = "test";
            # WHY: same dispatch as the check entry, for the same reason: a store
            # tree carries no installed-distribution metadata for the entry-point
            # lookup, so the wrapper calls the module directly.
            pythonModules = [
              "nucleus"
              "nucleus_test"
            ];
            text = ''
              exec ${pythonEnv}/bin/python -c 'import sys; sys.path.insert(0, sys.argv[1]); from nucleus import Invocation; from nucleus_test import main; raise SystemExit(main(Invocation("test", tuple(sys.argv[2:]), frozenset(), {})))' ${placeholder "out"}/src "$@"
            '';
            runtimeInputs = [
              pkgs.bash
              # WHY: the Pi extension pytest wrappers run bun test over the extension source.
              pkgs.bun
              pkgs.check-jsonschema
              pkgs.findutils
              pkgs.git
              pkgs.jq
              # WHY: the pytest step and the POSIX suites' Python probes run through uv.
              pkgs.uv
              # WHY: the suites run scripts that print through this command.
              nucleusUtils
              pkgs.powershell
              pkgs.ripgrep
              # WHY: the system-config-eval step generates a throwaway age key
              # for CI and decrypts host sops secrets through this runner.
              pkgs.age
              pkgs.sops
              # WHY: the runner image ships no zsh, and two suites need it.
              pkgs.zsh
              # WHY: android-config-tests needs zip, which Ubuntu does not ship.
              pkgs.zip
              (import ./modules/lib/python-env.nix { inherit pkgs; })
              treefmtWrapper
            ];
          };
          nucleus-update = nucleusApp {
            name = "update";
            # WHY the direct module call: a store tree carries no installed
            # distribution metadata for the entry-point lookup.
            pythonModules = [
              "nucleus"
              "nucleus_update"
            ];
            text = ''
              exec ${pythonEnv}/bin/python -c 'import sys; sys.path.insert(0, sys.argv[1]); from nucleus import Invocation; from nucleus_update import main; raise SystemExit(main(Invocation("update", tuple(sys.argv[2:]), frozenset(), {})))' ${placeholder "out"}/src "$@"
            '';
            runtimeInputs = [
              pkgs.gnupg
              pkgs.sops
            ];
          };
          nucleus-vm = nucleusApp {
            name = "vm";
            # WHY the direct module call: a store tree carries no installed-
            # distribution metadata for the entry-point lookup.
            pythonModules = [
              "nucleus"
              "nucleus_vm"
            ];
            text = ''
              exec ${pythonEnv}/bin/python -c 'import sys; sys.path.insert(0, sys.argv[1]); from nucleus import Invocation; from nucleus_vm import main; raise SystemExit(main(Invocation("vm", tuple(sys.argv[2:]), frozenset(), {})))' ${placeholder "out"}/src "$@"
            '';
            runtimeInputs = [
              pkgs.android-tools
              pkgs.jq
            ];
          };
        };

      nucleusAppsMac = mkNucleusApps pkgsMac (mkTreefmtWrapper systems.mac pkgsMac);
      nucleusAppsLinux = mkNucleusApps pkgsLinux (mkTreefmtWrapper systems.linux pkgsLinux);

      # WHY: nucleus apply adds this to the flake-inputs profile after a successful
      # rebuild, so GC cannot prune the *-source paths the next evaluation needs.
      mkFlakeInputsPkg =
        pkgs: inputs:
        pkgs.runCommand "flake-inputs" { } (
          ''
            mkdir -p "$out"
          ''
          + pkgs.lib.concatStringsSep "\n" (
            pkgs.lib.mapAttrsToList (n: v: ''
              ln -s "${v}" "$out/${n}"
            '') inputs
          )
        );

      flakeInputsMac = {
        hermes-agent = hermes-agent;
        darwin = darwin;
        home-manager = home-manager;
        nix-vscode-extensions = nix-vscode-extensions;
        nixpkgs = nixpkgs;
        nixpkgs-next = nixpkgs-next;
        rust-overlay = rust-overlay;
        sops-nix = sops-nix;
        treefmt-nix = treefmt-nix;
        nix-homebrew = nix-homebrew;
        homebrew-core = homebrew-core;
        homebrew-cask = homebrew-cask;
        openai-tools = openai-tools;
        smudge-smudge = smudge-smudge;
        mac-app-util = mac-app-util;
        nixos-generators = nixos-generators;
        brew-src = nix-homebrew.inputs.brew-src;
        nixlib = nixos-generators.inputs.nixlib;
      };
      flakeInputsLinux = flakeInputsMac;

      # WHY per-host: a shared derivation would force a cross-system build no
      # configured builder can satisfy. Not a nucleus app, so never on PATH.
      # WHY the python entry: the watchdog rule table and both POSIX supervisor
      # backends are nucleus_windows.watchdog and nucleus_svc.supervisors, so the
      # shell file that used to hold them is gone.
      serviceWatchdogPkgMac = writeNucleusShellApplication pkgsMac {
        name = "service-watchdog";
        pythonModules = [
          "nucleus"
          "nucleus_svc"
          "nucleus_windows"
        ];
        text = ''
          exec ${
            import ./modules/lib/python-env.nix { pkgs = pkgsMac; }
          }/bin/python -c 'import sys; sys.path.insert(0, sys.argv[1]); from nucleus_windows.service_entries import watchdog_main; raise SystemExit(watchdog_main(tuple(sys.argv[2:])))' ${placeholder "out"}/src "$@"
        '';
        runtimeInputs = [ pkgsMac.jq ];
      };
      serviceWatchdogPkgLinux = writeNucleusShellApplication pkgsLinux {
        name = "service-watchdog";
        pythonModules = [
          "nucleus"
          "nucleus_svc"
          "nucleus_windows"
        ];
        text = ''
          exec ${
            import ./modules/lib/python-env.nix { pkgs = pkgsLinux; }
          }/bin/python -c 'import sys; sys.path.insert(0, sys.argv[1]); from nucleus_windows.service_entries import watchdog_main; raise SystemExit(watchdog_main(tuple(sys.argv[2:])))' ${placeholder "out"}/src "$@"
        '';
        runtimeInputs = [ pkgsLinux.jq ];
      };

      # WHY not a mkNucleusApps entry: this runs the MacBook activation steps, it
      # is not a nucleus command. It is injected into nucleusApps for the Darwin
      # hosts only, so it never lands on a Linux PATH and carries no completion
      # or --help surface. Each verb is a module of src/nucleus_macos.
      macosStepPkg = writeNucleusShellApplication pkgsMac {
        name = "macos";
        pythonModules = [
          "nucleus"
          "nucleus_apply"
          # WHY nucleus_cloud: nucleus_svc.cli imports nucleus_svc.daemons,
          # which imports nucleus_cloud.main, and heartbeat_betterdisplay
          # reaches nucleus_svc.cli through its package __init__.
          "nucleus_cloud"
          "nucleus_integrations"
          # WHY nucleus_logs: nucleus_macos.menu_bar and app_autostart import
          # nucleus_integrations, whose modules import nucleus_apply.console
          # through nucleus_apply.__init__ -> cli -> activation, which imports
          # nucleus_logs.
          "nucleus_logs"
          "nucleus_macos"
          "nucleus_svc"
          # WHY nucleus_utils: the same nucleus_apply activation import reaches
          # nucleus_utils.configs and nucleus_utils.editors.
          "nucleus_utils"
          # WHY nucleus_windows: nucleus_svc.cli imports
          # nucleus_windows.host_services when nucleus_svc loads.
          "nucleus_windows"
        ];
        text = ''
          # WHY -m and an exported PYTHONPATH: the package dispatches a verb by
          # module name, and a store tree carries no installed-distribution
          # metadata for the entry-point lookup.
          export PYTHONPATH=${placeholder "out"}/src
          exec ${import ./modules/lib/python-env.nix { pkgs = pkgsMac; }}/bin/python -m nucleus_macos "$@"
        '';
        runtimeInputs = [ pkgsMac.coreutils ];
      };

    in
    {
      # WHY pin the engines here: the apply script must not find rebuild binaries on PATH.
      apps = {
        "${systems.mac}" = mkNucleusAppsAsFlakeApps nucleusAppsMac // {
          darwin-rebuild = {
            type = "app";
            program = "${darwin.packages.${systems.mac}.darwin-rebuild}/bin/darwin-rebuild";
          };
          nixos-generators = nixos-generators.apps.${systems.mac}.default;
        };
        "${systems.linux}" = mkNucleusAppsAsFlakeApps nucleusAppsLinux // {
          home-manager = {
            type = "app";
            program = "${home-manager.packages.${systems.linux}.home-manager}/bin/home-manager";
          };
          nixos-rebuild = {
            type = "app";
            program = "${pkgsLinux.nixos-rebuild}/bin/nixos-rebuild";
          };
          nixos-generators = nixos-generators.apps.${systems.linux}.default;
        };
      };

      # Home Manager is embedded so one `darwin-rebuild switch` activates system and user config.
      darwinConfigurations.MacBook = darwin.lib.darwinSystem {
        # WHY share the set: one allowUnfree policy for system and embedded HM evals.
        pkgs = pkgsMac;
        specialArgs = {
          hostName = "MacBook";
          inherit username repoRoot;
          users = usersMacBook;
          inherit
            homebrew-core
            homebrew-cask
            openai-tools
            smudge-smudge
            ;
          # WHY the two extra entries: both are Darwin-only payloads, so they are
          # injected here rather than registered for every system.
          nucleusApps = nucleusAppsMac // {
            nucleus-macos = macosStepPkg;
            nucleus-service-watchdog = serviceWatchdogPkgMac;
          };
          treefmtPackage = mkTreefmtWrapper systems.mac pkgsMac;
        };
        system = systems.mac;
        modules = [
          ./hosts/MacBook/default.nix
          sops-nix.darwinModules.sops
          ./modules/env/env-secrets-sops.nix
          nix-homebrew.darwinModules.nix-homebrew
          home-manager.darwinModules.home-manager
          {
            # WHY: a first activation must not abort on existing dotfiles.
            home-manager.backupFileExtension = "bak";

            # WHY: reuse the system instance instead of evaluating it twice.
            home-manager.useGlobalPkgs = true;
            home-manager.useUserPackages = true;
            home-manager.extraSpecialArgs = {
              hostName = "MacBook";
              inherit nixpkgs username repoRoot;
              users = usersMacBook;
              hermes-agent = hermes-agent;
              mac-app-util = mac-app-util;
              nucleusApps = nucleusAppsMac // {
                nucleus-macos = macosStepPkg;
                nucleus-service-watchdog = serviceWatchdogPkgMac;
              };
              vsCodeMarketplace = vsCodeMarketplaceMac;
              treefmtPackage = mkTreefmtWrapper systems.mac pkgsMac;
            };
            home-manager.users = mkHomeManagerUsers "MacBook" ./modules/home.nix usersMacBook;
          }
        ];
      };

      nixosConfigurations.NixOS = nixpkgs.lib.nixosSystem {
        # WHY: same pinned set and unfree policy as the Darwin host.
        pkgs = pkgsLinux;
        specialArgs = {
          hostName = "NixOS";
          inherit username repoRoot;
          users = usersNixOS;
          nucleusApps = nucleusAppsLinux // {
            nucleus-service-watchdog = serviceWatchdogPkgLinux;
          };
          treefmtPackage = mkTreefmtWrapper systems.linux pkgsLinux;
        };
        system = systems.linux;
        modules = [
          ./hosts/NixOS/default.nix
          sops-nix.nixosModules.sops
          ./modules/env/env-secrets-sops.nix
          home-manager.nixosModules.home-manager
          {
            home-manager.backupFileExtension = "bak";

            home-manager.useGlobalPkgs = true;
            home-manager.useUserPackages = true;
            home-manager.extraSpecialArgs = {
              hostName = "NixOS";
              inherit nixpkgs username repoRoot;
              users = usersNixOS;
              hermes-agent = hermes-agent;
              nucleusApps = nucleusAppsLinux // {
                nucleus-service-watchdog = serviceWatchdogPkgLinux;
              };
              vsCodeMarketplace = vsCodeMarketplaceLinux;
              treefmtPackage = mkTreefmtWrapper systems.linux pkgsLinux;
            };
            home-manager.users = mkHomeManagerUsers "NixOS" ./modules/home.nix usersNixOS;
          }
        ];
      };

      formatter = {
        "${systems.mac}" = mkTreefmtWrapper systems.mac pkgsMac;
        "${systems.linux}" = mkTreefmtWrapper systems.linux pkgsLinux;
      };

      packages = {
        "${systems.mac}" =
          let
            nucleusAppsJson = pkgsMac.writeText "nucleus-apps.json" (
              (import ./modules/lib/json.nix { lib = nixpkgs.lib; }).toSortedJSON {
                "$schema" = "./nucleus-apps.schema.json";
                commands =
                  let
                    names = builtins.attrNames nucleusAppsMac;
                    nucleus = builtins.filter (n: builtins.substring 0 8 n == "nucleus-") names;
                    short = builtins.map (n: builtins.substring 8 ((builtins.stringLength n) - 8) n) nucleus;
                  in
                  builtins.sort builtins.lessThan short;
              }
            );
          in
          {
            treefmt = mkTreefmtWrapper systems.mac pkgsMac;
            bootstrap-deps = pkgsMac.symlinkJoin {
              name = "bootstrap-deps";
              paths = map (bootstrapToolPath systems.mac pkgsMac) (
                bootstrapToolsForPlatform "provision" "darwin"
              );
              passthru.toolNames = bootstrapToolsForPlatform "provision" "darwin";
            };
            bootstrap-check-deps = pkgsMac.symlinkJoin {
              name = "bootstrap-check-deps";
              paths = map (bootstrapToolPath systems.mac pkgsMac) (bootstrapToolsForPlatform "check" "darwin");
              passthru.toolNames = bootstrapToolsForPlatform "check" "darwin";
            };
            nucleus-apps = nucleusAppsJson;
          }
          // nucleusAppsMac
          // {
            flakeInputs = mkFlakeInputsPkg pkgsMac flakeInputsMac;
          };
        "${systems.linux}" =
          let
            nucleusAppsJson = pkgsLinux.writeText "nucleus-apps.json" (
              (import ./modules/lib/json.nix { lib = nixpkgs.lib; }).toSortedJSON {
                "$schema" = "./nucleus-apps.schema.json";
                commands =
                  let
                    names = builtins.attrNames nucleusAppsLinux;
                    nucleus = builtins.filter (n: builtins.substring 0 8 n == "nucleus-") names;
                    short = builtins.map (n: builtins.substring 8 ((builtins.stringLength n) - 8) n) nucleus;
                  in
                  builtins.sort builtins.lessThan short;
              }
            );
          in
          {
            treefmt = mkTreefmtWrapper systems.linux pkgsLinux;
            bootstrap-deps = pkgsLinux.symlinkJoin {
              name = "bootstrap-deps";
              paths = map (bootstrapToolPath systems.linux pkgsLinux) (
                bootstrapToolsForPlatform "provision" "linux"
              );
              passthru.toolNames = bootstrapToolsForPlatform "provision" "linux";
            };
            bootstrap-check-deps = pkgsLinux.symlinkJoin {
              name = "bootstrap-check-deps";
              paths = map (bootstrapToolPath systems.linux pkgsLinux) (bootstrapToolsForPlatform "check" "linux");
              passthru.toolNames = bootstrapToolsForPlatform "check" "linux";
            };
            nucleus-apps = nucleusAppsJson;
          }
          // nucleusAppsLinux
          // {
            flakeInputs = mkFlakeInputsPkg pkgsLinux flakeInputsLinux;
          };
      };

      # Committed as src/hosts/Windows/system/winget-packages.json and read by
      # the Windows apply, since Windows does not evaluate Nix.
      winget-packages = pkgsMac.writeText "winget-packages.json" (
        let
          evaluated = nixpkgs.lib.evalModules {
            prefix = [ ];
            modules = [
              ./modules/core.nix
              {
                # core.nix reads this for macOS backend selection; unused in this eval.
                nucleus.packages.selection.backend = "policy";
              }
              # core.nix sets `assertions`, normally provided by NixOS/nix-darwin.
              {
                options.assertions = nixpkgs.lib.mkOption {
                  type = nixpkgs.lib.types.listOf nixpkgs.lib.types.attrs;
                  default = [ ];
                  internal = true;
                };
              }
            ];
            specialArgs = {
              lib = nixpkgs.lib;
              pkgs = pkgsMac;
              options = { };
              # core.nix resolves the host from the `hostName` module arg.
              hostName = "Windows";
            };
          };
        in
        (import ./modules/lib/json.nix { lib = nixpkgs.lib; }).toSortedJSON {
          "$schema" = "./winget-packages.schema.json";
          packages = evaluated.config.nucleus.windows.wingetPackages.packages;
        }
      );

      devShells = {
        "${systems.mac}" = {
          default =
            let
              # WHY: rust-overlay pins the toolchain so the devShell stays reproducible.
              rustToolchain =
                if builtins.pathExists ../rust-toolchain.toml then
                  pkgsDevMac.rust-bin.fromRustupToolchainFile ../rust-toolchain.toml
                else
                  pkgsDevMac.rust-bin.stable.latest.default;
            in
            pkgsDevMac.mkShell {
              packages = [
                pkgsDevMac.actionlint
                pkgsDevMac.bun
                (mkTreefmtWrapper systems.mac pkgsDevMac)
                pkgsDevMac.packer
                pkgsDevMac.pinact
                pkgsDevMac.powershell
                pkgsDevMac.prek
                rustToolchain
                pkgsDevMac.shfmt
                pkgsDevMac.taplo
                pkgsDevMac.uv
                pkgsDevMac.yamllint
                pkgsDevMac.zizmor
              ];
              # WHY: the macOS linker needs -liconv; glibc ships it on Linux.
              buildInputs = [ pkgsDevMac.libiconv ];
              # WHY: CMake projects use CMAKE_C_COMPILER_LAUNCHER from env-secrets.
              CC = "${pkgsDevMac.sccache}/bin/sccache ${pkgsDevMac.llvmPackages.clang}/bin/clang";
              CXX = "${pkgsDevMac.sccache}/bin/sccache ${pkgsDevMac.llvmPackages.clang}/bin/clang++";
              # WHY: `nix print-dev-env` does not inherit the parent shell's
              # variables, so print-dev-env must emit EDITOR/VISUAL itself.
              EDITOR = "nvim";
              VISUAL = "nvim";
            };
          bootstrap = pkgsMac.mkShell {
            packages = [
              pkgsMac.gnupg
              pkgsMac.sops
              pkgsMac.ssh-to-age
            ];
          };
        };
        "${systems.linux}" = {
          default =
            let
              rustToolchain =
                if builtins.pathExists ../rust-toolchain.toml then
                  pkgsDevLinux.rust-bin.fromRustupToolchainFile ../rust-toolchain.toml
                else
                  pkgsDevLinux.rust-bin.stable.latest.default;
            in
            pkgsDevLinux.mkShell {
              packages = [
                pkgsDevLinux.actionlint
                pkgsDevLinux.bun
                (mkTreefmtWrapper systems.linux pkgsDevLinux)
                pkgsDevLinux.packer
                pkgsDevLinux.pinact
                pkgsDevLinux.powershell
                pkgsDevLinux.prek
                rustToolchain
                pkgsDevLinux.shfmt
                pkgsDevLinux.taplo
                pkgsDevLinux.uv
                pkgsDevLinux.yamllint
                pkgsDevLinux.zizmor
              ];
              # WHY: CMake projects use CMAKE_C_COMPILER_LAUNCHER from env-secrets.
              CC = "${pkgsDevLinux.sccache}/bin/sccache ${pkgsDevLinux.llvmPackages.clang}/bin/clang";
              CXX = "${pkgsDevLinux.sccache}/bin/sccache ${pkgsDevLinux.llvmPackages.clang}/bin/clang++";
              EDITOR = "nvim";
              VISUAL = "nvim";
            };
          bootstrap = pkgsLinux.mkShell {
            packages = [
              pkgsLinux.gnupg
              pkgsLinux.sops
              pkgsLinux.ssh-to-age
            ];
          };
        };
      };

      homeConfigurations.${username} = home-manager.lib.homeManagerConfiguration {
        extraSpecialArgs = {
          hostName = "NixOS";
          inherit
            nixpkgs
            username
            repoRoot
            hermes-agent
            ;
          users = usersNixOS;
          nucleusApps = nucleusAppsLinux // {
            nucleus-service-watchdog = serviceWatchdogPkgLinux;
          };
          vsCodeMarketplace = vsCodeMarketplaceLinux;
          treefmtPackage = mkTreefmtWrapper systems.linux pkgsLinux;
        };
        modules = [
          {
            _module.args = {
              hostName = "NixOS";
              managedUsername = username;
              managedUser = usersNixOS.${username};
            };
          }
          sops-nix.homeManagerModules.sops
          ./modules/home.nix
        ];
        pkgs = pkgsLinux;
      };
    };
}
