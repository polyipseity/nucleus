# src/nucleus_macos/host/ntfs-3g.nix - build polyipseity/ext.ntfs-3g from source against fuse-t.
#
# WHY from source in activation and not from nixpkgs: the fork links
# /usr/local/lib/libfuse-t.dylib, an impure dependency a sandbox build cannot
# resolve, so the build runs in activation after Homebrew has installed fuse-t.
{
  lib,
  pkgs,
  nucleusApps,
  ...
}:
let
  appleSdkEnhanced = import ../../nucleus_macos/apple-sdk-enhanced.nix { inherit pkgs lib; };
  sdkRoot = "${appleSdkEnhanced}/Platforms/MacOSX.platform/Developer/SDKs/MacOSX.sdk";
  # WHY sdkIdentity and not sdkRoot or sdkDevDir: appleSdkEnhanced is a symlinkJoin
  # whose store path churns with every build-tool update even when the SDK itself
  # is unchanged, so the stable semantic identity is the upstream package name.
  # ref: src/nucleus_macos/apple-sdk-enhanced.nix -- same pkgs.apple-sdk_27 SDK base.
  sdkIdentity = pkgs.apple-sdk_27.name;
  # WHY: the nix clang-wrapper's darwin-sdk-setup.bash overrides SDKROOT from
  # DEVELOPER_DIR_arm64_apple_darwin (set by xcode-select --switch) or a
  # hardcoded apple-sdk-14.4 fallback, so pointing that variable at the enhanced
  # SDK root is what makes the wrapper resolve the right SDK instead of failing
  # with "unable to find sdk: 'macosx'".
  sdkDevDir = appleSdkEnhanced;
  # WHY sourceRevision and sourceHash and not the fetched tree's store path: the
  # fetch output path is implementation detail, while the pinned revision and
  # content hash are the stable semantic source identity.
  sourceRevision = "f0e5cb0274e30334dd03aefb4fd5a14c239e6756";
  sourceHash = "sha256-35c5H2q1/YsKiyFXC/nd5Ax3fngpcGL0J1TkX2Vk+5M=";
  ntfs3gSrc = pkgs.fetchFromGitHub {
    owner = "polyipseity";
    repo = "ext.ntfs-3g";
    rev = sourceRevision;
    hash = sourceHash;
  };

  # Build tools referenced by nix store path so they resolve during activation.
  # WHY gnum4, gnused, and gnugrep: libtoolize runs gm4 --version, and the autotools
  # probes call GNU sed and grep, which the build otherwise looks for on the host.
  buildToolsPath = lib.makeBinPath (
    with pkgs;
    [
      autoconf
      automake
      gnum4
      gnugrep
      gnumake
      gnused
      libtool
      llvmPackages.clang
      pkg-config
    ]
  );

  # aclocal needs the m4 macros Nix installs (libtool.m4, pkg.m4).
  aclocalPath = lib.concatStringsSep ":" [
    "${pkgs.libtool}/share/aclocal"
    "${pkgs.pkg-config}/share/aclocal"
  ];

  # WHY the explicit GNU tool paths: autotools reads M4, SED, and GREP from the
  # environment and would otherwise fall back to the host's BSD copies, which
  # lack the GNU behavior the fork's probes assume; these name the same store
  # tools buildToolsPath puts on PATH.
  m4 = "${pkgs.gnum4}/bin/m4";
  sed = "${pkgs.gnused}/bin/sed";
  grep = "${pkgs.gnugrep}/bin/grep";

  cryptoPatchPath = ./patches/ntfs-3g-crypto.patch;
  rootbindirPatchPath = ./patches/ntfs-3g-rootbindir.patch;
  installHookPatchPath = ./patches/ntfs-3g-install-hook.patch;
  fuseProviderPatchPath = ./patches/ntfs-3g-fuse-provider.patch;

  # fuse-t's fuse-t.pc declares "Cflags: -I/usr/local/include/fuse" (a symlink into
  # the fuse-t application support tree), but the fork's configure.ac has no fuse
  # cflags check, so the include directory and the offset-bits define are passed
  # explicitly here.
  cppFlags = "-I/usr/local/include/fuse -D_FILE_OFFSET_BITS=64";
  # WHY the rpath: /usr/local/lib/libfuse-t.dylib carries the install name
  # @rpath/libfuse-t.dylib (otool -D), so linking it, by absolute path or not,
  # records @rpath/libfuse-t.dylib in the binary and dyld aborts with "no LC_RPATH's
  # found" unless the binary also carries /usr/local/lib as an rpath.
  # WHY CoreFoundation: ENABLE_NFCONV defaults on darwin, so unistr.c calls
  # CoreFoundation APIs that upstream's Makefile.am never links. linkFlags flows
  # only into make LDFLAGS, so autoconf probes are unaffected.
  linkFlags = "-framework CoreFoundation -Wl,-rpath,/usr/local/lib";
  configureFlags = "--with-fuse=external --prefix=/usr/local --disable-crypto --disable-plugins";
  clangBin = "${pkgs.llvmPackages.clang}/bin/clang";
  clangxxBin = "${pkgs.llvmPackages.clang}/bin/clang++";
  # WHY gnu17 and not the autoconf-detected gnu23: clang 21 makes an undeclared
  # call a hard error under gnu23, so every AC_CHECK_FUNC probe fails and
  # configure aborts with "Unable to find libdl". gnu17 makes it a warning.
  cFlags = "-std=gnu17";
  cxxFlags = "-std=gnu17";
  # WHY the fingerprint is computed in build_ntfs3g.py and not here: the fuse-t
  # provider digest lives outside the Nix store and is observed during activation,
  # so this expression exports the stable semantic inputs and the raw build-tool
  # paths only for the build environment.
in
{
  system.activationScripts.postActivation.text = lib.mkBefore ''
    "${nucleusApps.nucleus}/bin/nucleus" apply internal macos build_ntfs3g \
      '${
        builtins.toJSON {
          inherit
            buildToolsPath
            aclocalPath
            m4
            sed
            grep
            cppFlags
            linkFlags
            configureFlags
            sdkRoot
            cFlags
            cxxFlags
            sdkDevDir
            sdkIdentity
            sourceHash
            sourceRevision
            ;
          ntfs3gSrc = "${ntfs3gSrc}";
          cc = clangBin;
          cxx = clangxxBin;
          cryptoPatchPath = "${cryptoPatchPath}";
          rootbindirPatchPath = "${rootbindirPatchPath}";
          installHookPatchPath = "${installHookPatchPath}";
          fuseProviderPatchPath = "${fuseProviderPatchPath}";
        }
      }'
  '';
}
