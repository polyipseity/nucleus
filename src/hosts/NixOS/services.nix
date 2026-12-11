# NixOS/services.nix - context-menu entries for Nautilus and Dolphin. Both
# delegate to one script that resolves the host manual through NUCLEUS_REPO_ROOT.
{
  config,
  lib,
  nucleusApps,
  pkgs,
  repoRoot,
  managedUsername ? null,
  username ? null,
  ...
}:
let
  effectiveUsername =
    if managedUsername != null then
      managedUsername
    else if username != null then
      username
    else
      config.home.username;
  overlay = (import ../../modules/lib/users-overlay.nix { inherit lib; }).mkUserOverlay {
    inherit effectiveUsername repoRoot;
  };

  # WHY a launcher file: Nautilus runs each script as a file with the selection
  # as argv and offers no place to spell a command line, so the hand-off is one
  # `exec` line with the live manual path baked in.
  openManualScript = pkgs.writeNucleusShellApplication {
    name = "open-manual";
    runtimeInputs = [ pkgs.xdg-utils ];
    text = ''
      exec xdg-open '${repoRoot}/src/hosts/NixOS/MANUAL.md' "$@"
    '';
  };

  # PDF optimization presets, numbered so they sort on every platform and kept
  # by hand in quality-descending order to match macOS and Windows.
  # check-suppress:config-method: method 1 (writable symlink) -- repo edits take effect without rebuild.
  # Nautilus Scripts cannot declare a MIME filter, so the wrapper asks
  # optimize-pdf to keep PDFs only (--pdf-only). WHY a launcher file rather than
  # a symlink: the preset is a baked argument, and Nautilus passes its own argv.
  optimizePdfPresets = [
    "default"
    "prepress"
    "printer"
    "ebook"
    "screen"
  ];

  mkOptimizePdfNautilus =
    preset:
    pkgs.writeNucleusShellApplication {
      name = "optimize-pdf-nautilus-${preset}";
      # WHY no runtimeInputs: nucleus-utils carries file, whose MIME probe does
      # the filtering Nautilus cannot declare.
      text = ''
        exec ${nucleusApps.nucleus-utils}/bin/nucleus-utils optimize-pdf --preset '${preset}' --pdf-only "$@"
      '';
    };

  optimizePdfNautilusScripts = builtins.listToAttrs (
    map (p: {
      name = p;
      value = "${mkOptimizePdfNautilus p}/bin/nucleus-optimize-pdf-nautilus-${p}";
    }) optimizePdfPresets
  );

  # Nautilus Scripts cannot declare a MIME filter, so this entry is offered for
  # every selection; strip-metadata reports whatever it could not process in a
  # modal dialog (--dialog). Declared input formats:
  # src/modules/lib/strip-metadata-types.nix. WHY a launcher file: same reason as
  # open-manual, the --dialog flag is a baked argument.
  stripMetadataNautilusScript = pkgs.writeNucleusShellApplication {
    name = "strip-metadata-nautilus";
    text = ''
      exec ${nucleusApps.nucleus-utils}/bin/nucleus-utils strip-metadata --dialog "$@"
    '';
  };
in
lib.mkIf pkgs.stdenv.hostPlatform.isLinux {
  home.file = {
    ".local/share/nautilus/scripts/open nucleus manual" = {
      source = "${openManualScript}/bin/nucleus-open-manual";
      executable = true;
    };

    ".local/share/nautilus/scripts/optimize PDF - (1) default" = {
      source = optimizePdfNautilusScripts.default;
      executable = true;
    };
    ".local/share/nautilus/scripts/optimize PDF - (2) prepress" = {
      source = optimizePdfNautilusScripts.prepress;
      executable = true;
    };
    ".local/share/nautilus/scripts/optimize PDF - (3) printer" = {
      source = optimizePdfNautilusScripts.printer;
      executable = true;
    };
    ".local/share/nautilus/scripts/optimize PDF - (4) ebook" = {
      source = optimizePdfNautilusScripts.ebook;
      executable = true;
    };
    ".local/share/nautilus/scripts/optimize PDF - (5) screen" = {
      source = optimizePdfNautilusScripts.screen;
      executable = true;
    };

    ".local/share/nautilus/scripts/strip metadata" = {
      source = "${stripMetadataNautilusScript}/bin/nucleus-strip-metadata-nautilus";
      executable = true;
    };

  };

  # Writable symlinks to the live repo, created against the LIVE repo root so repo
  # edits take effect without a rebuild. These run before
  # protectOutOfStoreSymlinks so the links get hardened.
  home.activation = {
    # The Dolphin action opens the live manual, so the symlink points at the
    # file itself rather than at a script that would only locate it.
    seedNucleusManual = lib.hm.dag.entryAfter [ "linkGeneration" ] ''
      "${nucleusApps.nucleus-utils}/bin/nucleus-utils" symlinks seed-writable \
        "${config.home.homeDirectory}/.local/lib/nucleus/manual.md" \
        "src/hosts/NixOS/MANUAL.md" \
    '';

    # check-suppress:config-method: method 1 (writable symlink) -- repo edits take effect without rebuild.
    seedNucleusManualDesktop = lib.hm.dag.entryAfter [ "linkGeneration" ] ''
      "${nucleusApps.nucleus-utils}/bin/nucleus-utils" symlinks seed-writable \
        "${config.home.homeDirectory}/.local/share/kio/servicemenus/nucleus-manual.desktop" \
        "${overlay.toRepoRelPath (overlay.selectFile "plasma" "desktop/nucleus-manual.desktop")}" \
    '';

    # Dolphin: right-click → optimize PDF (5 presets as sub-actions).
    # check-suppress:config-method: method 1 (writable symlink) -- the GS PDF Opt preset file can be updated in-place; no rebuild needed after adding/changing presets.
    seedNucleusOptimizePdfDesktop = lib.hm.dag.entryAfter [ "linkGeneration" ] ''
      "${nucleusApps.nucleus-utils}/bin/nucleus-utils" symlinks seed-writable \
        "${config.home.homeDirectory}/.local/share/kio/servicemenus/nucleus-optimize-pdf.desktop" \
        "${overlay.toRepoRelPath (overlay.selectFile "plasma" "desktop/nucleus-optimize-pdf.desktop")}" \
    '';

    # Dolphin: right-click → strip metadata (all metadata-supportable formats).
    # check-suppress:config-method: method 1 (writable symlink) -- the desktop file can be updated in-place; no rebuild needed.
    seedNucleusStripMetadataDesktop = lib.hm.dag.entryAfter [ "linkGeneration" ] ''
      "${nucleusApps.nucleus-utils}/bin/nucleus-utils" symlinks seed-writable \
        "${config.home.homeDirectory}/.local/share/kio/servicemenus/nucleus-strip-metadata.desktop" \
        "${overlay.toRepoRelPath (overlay.selectFile "plasma" "desktop/nucleus-strip-metadata.desktop")}" \
    '';
  };
}
