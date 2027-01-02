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
      # (PR #84178). The `voice` dependency group is excluded in src/nucleus_utils/hermes-agent.nix.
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
      url = "github:Homebrew/brew/7.0.22";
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
        import ./nucleus/users/registry.nix {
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

      nixpkgsOverrides = import ./nucleus_packages/nixpkgs-overrides.nix {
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
                  # WHY from the env pin: bootstrap verifies this package against
                  # NUCLEUS_GNUPG_VERSION, so one pin decides the POSIX package
                  # and the Windows installer together.
                  version = bootstrapPosixValues.NUCLEUS_GNUPG_VERSION;
                  src = prev.fetchurl {
                    url = "mirror://gnupg/gnupg/gnupg-${version}.tar.bz2";
                    hash = "sha256-vxSdAaK5/MDkWJuK6Gl9PVxVfqSO2Vo/pV3TsRh+YDk=";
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

      # App launcher builder: `$out/bin/${binary}` runs one command line with
      # the Python packages it names at `$out/src`. The single nucleus package
      # passes binary = "nucleus"; launcher call sites (Nautilus scripts) keep
      # the default `nucleus-${name}` filename. The body is one `exec` line, the
      # form a Nautilus or Automator payload needs because those launch a file
      # rather than an argv.
      writeNucleusShellApplication =
        pkgs:
        {
          name,
          binary ? "nucleus-${name}",
          runtimeInputs ? [ ],
          extraEnv ? { },
          text,
          pythonModules ? [ ],
        }:
        let
          inherit (pkgs) lib;
          thisScriptTree = pkgs.callPackage ./nucleus/config/script-tree.nix { inherit pythonModules; };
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
            cat > "$out/bin/${binary}" << 'WRAPPER'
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
            chmod +x "$out/bin/${binary}"
          '';

      # WHY: apps derives from the same package as PATH and `packages`, so
      # `nix run .#nucleus` cannot drift from the installed binary.
      mkNucleusFlakeApps = pkg: {
        nucleus = {
          type = "app";
          program = "${pkg}/bin/nucleus";
        };
      };

      mkTreefmtWrapper = _system: pkgs: treefmt-nix.lib.mkWrapper pkgs ./treefmt.nix;

      # The flat env files are the single declaration of bootstrap membership.
      # Provision keys come from the platform file and check-only keys from the
      # shared check file; neither family carries a hand-maintained tool list.
      # WHY strict lines, duplicate keys, and cross-file overlap:
      #   nucleus_bootstrap.versions rejects the same shapes, so a malformed pin,
      #   a repeated key, or a key declared in both a platform file and the shared
      #   check file fails evaluation.
      readBootstrapEnv =
        file:
        let
          rawLines = builtins.filter builtins.isString (builtins.split "\n" (builtins.readFile file));
          isPinLine =
            line:
            let
              trimmed = nixpkgs.lib.strings.trim line;
            in
            trimmed != "" && !(nixpkgs.lib.strings.hasPrefix "#" trimmed);
          parseLine =
            line:
            if builtins.match "NUCLEUS_[A-Z0-9_]+=.*" line == null then
              throw "bootstrap env ${toString file}: invalid bootstrap pin line: ${line}"
            else
              let
                parts = nixpkgs.lib.strings.splitString "=" line;
                name = builtins.head parts;
              in
              {
                inherit name;
                value = nixpkgs.lib.strings.concatStringsSep "=" (builtins.tail parts);
              };
          entries = map parseLine (builtins.filter isPinLine rawLines);
          uniqueNames = builtins.foldl' (
            acc: entry:
            if builtins.elem entry.name acc then
              throw "bootstrap env ${toString file}: duplicate bootstrap pin key ${entry.name}"
            else
              acc ++ [ entry.name ]
          ) [ ] entries;
        in
        builtins.deepSeq uniqueNames (builtins.listToAttrs entries);
      # WHY under src/: path flake evaluation copies only src/, so these files
      # must live inside the flake source; scripts/bootstrap.*.env are symlinks
      # to the same content.
      bootstrapCheckValues = readBootstrapEnv ./bootstrap/bootstrap.check.env;
      bootstrapRejectOverlap =
        platformFile: platformValues:
        let
          checkFile = ./bootstrap/bootstrap.check.env;
          overlap = builtins.filter (key: builtins.hasAttr key bootstrapCheckValues) (
            builtins.attrNames platformValues
          );
        in
        if overlap != [ ] then
          throw "bootstrap env ${toString platformFile}: bootstrap pin key ${builtins.head overlap} is also declared in ${toString checkFile}"
        else
          platformValues;
      bootstrapPosixValues = bootstrapRejectOverlap ./bootstrap/bootstrap.posix.env (
        readBootstrapEnv ./bootstrap/bootstrap.posix.env
      );
      bootstrapWindowsValues = bootstrapRejectOverlap ./bootstrap/bootstrap.windows.env (
        readBootstrapEnv ./bootstrap/bootstrap.windows.env
      );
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
      # WHY explicit: treefmt is POSIX-scoped because the wrapper is only
      # produced for POSIX systems and Windows bootstrap provisions no treefmt.
      bootstrapExplicitScope = tool: if tool == "treefmt" then "posix" else null;
      bootstrapToolScope =
        platform: tool:
        let
          values =
            if platform == "windows" then
              bootstrapWindowsValues // bootstrapCheckValues
            else
              bootstrapPosixValues // bootstrapCheckValues;
          key = "NUCLEUS_${builtins.replaceStrings [ "-" ] [ "_" ] (nixpkgs.lib.strings.toUpper tool)}_SCOPE";
          declared = if builtins.hasAttr key values then builtins.getAttr key values else null;
          explicit = bootstrapExplicitScope tool;
        in
        if explicit != null then explicit else declared;
      bootstrapToolsForPlatform =
        section: platform:
        let
          platformValues = if platform == "windows" then bootstrapWindowsValues else bootstrapPosixValues;
          selectedValues = if section == "check" then bootstrapCheckValues else platformValues;
          posixPlatform = platform == "darwin" || platform == "linux";
        in
        builtins.filter (
          tool:
          tool != "nix"
          # WHY: uv is entry-owned by bootstrap.sh/bootstrap.ps1; the flake does
          # not expose it as a bootstrap package.
          && tool != "uv"
          && (
            let
              scope = bootstrapToolScope platform tool;
            in
            scope == null || scope == platform || (scope == "posix" && posixPlatform)
          )
        ) (bootstrapUnique (map bootstrapToolFromKey (builtins.attrNames selectedValues)));
      bootstrapNixpkgsAttr =
        tool:
        # WHY: Nixpkgs names the 7-Zip package _7zz and the PowerShell package
        # powershell, while the go implementation of yq is yq-go.
        if tool == "7zip" then
          "_7zz"
        else if tool == "pwsh" then
          "powershell"
        else if tool == "yq" then
          "yq-go"
        else
          tool;
      bootstrapToolPath =
        system: pkgs: tool:
        if tool == "treefmt" then mkTreefmtWrapper system pkgs else pkgs.${bootstrapNixpkgsAttr tool};
      bootstrapToolPackages =
        system: pkgs: platform:
        builtins.listToAttrs (
          map
            (tool: {
              name = "bootstrap-${tool}";
              value = bootstrapToolPath system pkgs tool;
            })
            (
              bootstrapUnique (
                (bootstrapToolsForPlatform "provision" platform) ++ (bootstrapToolsForPlatform "check" platform)
              )
            )
        );

      # Single registration surface: the one nucleus package carries every
      # command as a subcommand, its Python packages in one script tree, and
      # the union of the per-command runtime binaries on PATH.
      mkNucleusPackage =
        pkgs: treefmtWrapper:
        let
          # WHY: one managed Python env for the check, test, and utility runtimes
          # (step 10/camilladsp heartbeat, harness merge-models, heartbeat suite
          # fixtures, and writing-lint) so no step guesses a package subset.
          pythonEnv = import ./nucleus/config/python-env.nix { inherit pkgs; };
          # WHY: the gc command needs the domain list without importing
          # preference-gc.nix.
          managedPrefDomains = import ./nucleus_macos/platform/preference-gc.nix { };
          # WHY the union: a store tree carries no installed-distribution
          # metadata for the entry-point lookup, so every command and the hidden
          # apply internal macos and svc daemon watchdog routes need their
          # import packages beside them in the shared tree.
          pythonModules = [
            "nucleus"
            "nucleus_ai"
            "nucleus_apply"
            "nucleus_bootstrap"
            "nucleus_check"
            "nucleus_cloud"
            "nucleus_config"
            "nucleus_gc"
            "nucleus_integrations"
            "nucleus_logs"
            "nucleus_macos"
            "nucleus_nixos"
            "nucleus_packages"
            "nucleus_svc"
            "nucleus_test"
            "nucleus_update"
            "nucleus_utils"
            "nucleus_vm"
            "nucleus_windows"
          ];
          wrapperText = interpreter: ''
            exec ${interpreter}/bin/python -c 'import sys; sys.path.insert(0, sys.argv[1]); from nucleus import Invocation; from nucleus.store import main; raise SystemExit(main(Invocation("nucleus", tuple(sys.argv[2:]), frozenset(), {})))' ${placeholder "out"}/src "$@"
          '';
          extraEnv = {
            MANAGED_PREF_DOMAINS = builtins.concatStringsSep " " managedPrefDomains.resetUserPreferenceDomains;
          };
        in
        let
          nucleusPackage = writeNucleusShellApplication pkgs {
            name = "nucleus";
            binary = "nucleus";
            inherit pythonModules extraEnv;
            text = wrapperText pythonEnv;
            runtimeInputs = [
              pkgs.actionlint
              # WHY age and sops: the test suite generates a throwaway age key and
              # decrypts host secrets, and apply and update decrypt through sops.
              pkgs.age
              pkgs.android-tools
              pkgs.bash
              pkgs.bun
              # WHY camilladsp, litellm, rclone: the svc daemon verbs name their
              # vendor binaries from this PATH.
              pkgs.camilladsp
              pkgs.check-jsonschema
              pkgs.coreutils
              pkgs.curl
              # WHY file: optimize-pdf --pdf-only probes the MIME type, which is
              # the only filter a Nautilus selection can get.
              pkgs.file
              pkgs.findutils
              pkgs.gawk
              pkgs.ghostscript
              pkgs.git
              pkgs.gnugrep
              pkgs.gnupg
              pkgs.gzip
              pkgs.home-manager
              pkgs.jq
              pkgs.litellm
              pkgs.nixf
              pkgs.openssh
              pkgs.packer
              pkgs.perlPackages.ImageExifTool
              pkgs.pinact
              pkgs.powershell
              pkgs.prek
              pythonEnv
              pkgs.rclone
              pkgs.shfmt
              pkgs.sops
              pkgs.ssh-to-age
              pkgs.taplo
              treefmtWrapper
              pkgs.uv
              pkgs.yamllint
              pkgs.yq-go
              pkgs.zizmor
              pkgs.zsh
            ]
            # WHY alsa-utils and the Linux guard: `aplay -l` is the heartbeat's
            # only device source, and alsa-utils does not exist on darwin.
            ++ pkgs.lib.optionals pkgs.stdenv.hostPlatform.isLinux [ pkgs.alsa-utils ];
          };
        in
        nucleusPackage
        // {
          passthru = (nucleusPackage.passthru or { }) // {
            # WHY: the layout test checks the script tree and wrapper without
            # building the runtime closure.
            layout = writeNucleusShellApplication pkgs {
              name = "nucleus";
              binary = "nucleus";
              inherit pythonModules extraEnv;
              text = wrapperText "/nonexistent-python";
              runtimeInputs = [ ];
            };
          };
        };

      nucleusAppsMac = {
        nucleus = mkNucleusPackage pkgsMac (mkTreefmtWrapper systems.mac pkgsMac);
      };
      nucleusAppsLinux = {
        nucleus = mkNucleusPackage pkgsLinux (mkTreefmtWrapper systems.linux pkgsLinux);
      };

      nucleusCommandNames = builtins.sort builtins.lessThan (builtins.attrNames nucleusAppsMac);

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

    in
    {
      # WHY pin the engines here: the apply script must not find rebuild binaries on PATH.
      apps = {
        "${systems.mac}" = mkNucleusFlakeApps nucleusAppsMac.nucleus // {
          darwin-rebuild = {
            type = "app";
            program = "${darwin.packages.${systems.mac}.darwin-rebuild}/bin/darwin-rebuild";
          };
          nixos-generators = nixos-generators.apps.${systems.mac}.default;
        };
        "${systems.linux}" = mkNucleusFlakeApps nucleusAppsLinux.nucleus // {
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
          nucleusApps = nucleusAppsMac;
          treefmtPackage = mkTreefmtWrapper systems.mac pkgsMac;
        };
        system = systems.mac;
        modules = [
          ./nucleus_macos/host/default.nix
          sops-nix.darwinModules.sops
          ./nucleus/environment/env-secrets-sops.nix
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
              nucleusApps = nucleusAppsMac;
              vsCodeMarketplace = vsCodeMarketplaceMac;
              treefmtPackage = mkTreefmtWrapper systems.mac pkgsMac;
            };
            home-manager.users = mkHomeManagerUsers "MacBook" ./nucleus/home.nix usersMacBook;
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
          nucleusApps = nucleusAppsLinux;
          treefmtPackage = mkTreefmtWrapper systems.linux pkgsLinux;
        };
        system = systems.linux;
        modules = [
          ./nucleus_nixos/host/default.nix
          sops-nix.nixosModules.sops
          ./nucleus/environment/env-secrets-sops.nix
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
              nucleusApps = nucleusAppsLinux;
              vsCodeMarketplace = vsCodeMarketplaceLinux;
              treefmtPackage = mkTreefmtWrapper systems.linux pkgsLinux;
            };
            home-manager.users = mkHomeManagerUsers "NixOS" ./nucleus/home.nix usersNixOS;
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
              (import ./nucleus/config/json.nix { lib = nixpkgs.lib; }).toSortedJSON {
                "$schema" = "./nucleus-apps.schema.json";
                commands = nucleusCommandNames;
              }
            );
          in
          {
            treefmt = mkTreefmtWrapper systems.mac pkgsMac;
            nucleus-apps = nucleusAppsJson;
          }
          // (bootstrapToolPackages systems.mac pkgsMac "darwin")
          // nucleusAppsMac
          // {
            flakeInputs = mkFlakeInputsPkg pkgsMac flakeInputsMac;
          };
        "${systems.linux}" =
          let
            nucleusAppsJson = pkgsLinux.writeText "nucleus-apps.json" (
              (import ./nucleus/config/json.nix { lib = nixpkgs.lib; }).toSortedJSON {
                "$schema" = "./nucleus-apps.schema.json";
                commands = nucleusCommandNames;
              }
            );
          in
          {
            treefmt = mkTreefmtWrapper systems.linux pkgsLinux;
            nucleus-apps = nucleusAppsJson;
          }
          // (bootstrapToolPackages systems.linux pkgsLinux "linux")
          // nucleusAppsLinux
          // {
            flakeInputs = mkFlakeInputsPkg pkgsLinux flakeInputsLinux;
          };
      };

      # WHY: apply and update resolve the lock-pinned nixpkgs path from this attrset
      # without building the flakeInputs package output.
      flakeInputs = flakeInputsMac;

      # Committed as src/nucleus_windows/host/system/winget-packages.json and read by
      # the Windows apply, since Windows does not evaluate Nix.
      winget-packages = pkgsMac.writeText "winget-packages.json" (
        let
          evaluated = nixpkgs.lib.evalModules {
            prefix = [ ];
            modules = [
              ./nucleus/core/default.nix
              {
                # core/default.nix reads this for macOS backend selection; unused in this eval.
                nucleus.packages.selection.backend = "policy";
              }
              # core/default.nix sets `assertions`, normally provided by NixOS/nix-darwin.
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
              # core/default.nix resolves the host from the `hostName` module arg.
              hostName = "Windows";
            };
          };
        in
        (import ./nucleus/config/json.nix { lib = nixpkgs.lib; }).toSortedJSON {
          "$schema" = "./winget-packages.schema.json";
          packages = evaluated.config.nucleus.windows.wingetPackages.packages;
        }
      );

      # WHY the devShell tools are nixpkgs attributes: scripts/bootstrap.posix.env,
      #   scripts/bootstrap.windows.env, and scripts/bootstrap.check.env name the
      #   authoritative bootstrap versions, while the devShell packages resolve
      #   from the pinned nixpkgs input through the shared override overlay in
      #   src/nucleus_packages/nixpkgs-overrides.nix so no version literal lives
      #   here. The overlay is the single place nixpkgs-next is named; the
      #   devShell block itself never reads nixpkgs-next.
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
                pkgsDevMac.age
                pkgsDevMac.bun
                (mkTreefmtWrapper systems.mac pkgsDevMac)
                pkgsDevMac.jq
                pkgsDevMac.nixf
                pkgsDevMac.packer
                pkgsDevMac.pinact
                pkgsDevMac.powershell
                pkgsDevMac.prek
                rustToolchain
                pkgsDevMac.shfmt
                pkgsDevMac.sops
                pkgsDevMac.taplo
                pkgsDevMac.uv
                pkgsDevMac.yamllint
                pkgsDevMac.yq-go
                pkgsDevMac.zizmor
                pkgsDevMac.zsh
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
                pkgsDevLinux.age
                pkgsDevLinux.bun
                (mkTreefmtWrapper systems.linux pkgsDevLinux)
                pkgsDevLinux.jq
                pkgsDevLinux.nixf
                pkgsDevLinux.packer
                pkgsDevLinux.pinact
                pkgsDevLinux.powershell
                pkgsDevLinux.prek
                rustToolchain
                pkgsDevLinux.shfmt
                pkgsDevLinux.sops
                pkgsDevLinux.taplo
                pkgsDevLinux.uv
                pkgsDevLinux.yamllint
                pkgsDevLinux.yq-go
                pkgsDevLinux.zizmor
                pkgsDevLinux.zsh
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
          nucleusApps = nucleusAppsLinux;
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
          ./nucleus/home.nix
        ];
        pkgs = pkgsLinux;
      };
    };
}
