---
description: "Use when any package must differ from the pinned nixpkgs, whether from nixpkgs-next or a local recipe."
name: "Temporary nixpkgs Overrides"
applyTo: "src/flake.nix, src/modules/packages/nixpkgs-overrides.nix, src/modules/packages/*.nix"
---

# Temporary nixpkgs overrides

`src/modules/packages/nixpkgs-overrides.nix` is the sole source for any package that must differ from the pinned `nixpkgs`. The source can be pinned `nixpkgs-next` or a local recipe under `src/modules/packages/`. The mechanism remains even when the file has no entries.

## Add an entry

Apply each entry to one package attribute through the shared overlay wired in `src/flake.nix`. No overrides elsewhere. Pick the shape that matches the source:

```nix
# nixpkgs-next, when the required version exists there
pkg = nixpkgsNext.legacyPackages.${prev.stdenv.hostPlatform.system}.pkg;

# local recipe, when no pinned input carries the needed version or behavior
pkg = prev.callPackage ./pkg.nix { };
```

A local recipe lives next to `nixpkgs-overrides.nix`. Any file it references with `./`, such as a patch, goes there too, because `./` resolves relative to the recipe. Python recipes need the matching scope, for example `nextPkgs.python3Packages.callPackage`, so their dependencies resolve together. Overlays later in `src/flake.nix` still see the entry through `prev`, so existing `overridePythonAttrs` fixes compose instead of being replaced.

## Required markers

Every overlay entry carries adjacent comment lines with all three markers, in both shapes:

- `# TEMPORARY:` why the override exists now.
- `# REMOVE WHEN:` the concrete condition that makes it obsolete.
- `# WHY:` why this source instead of the pinned `nixpkgs`. For a local recipe, say why neither pin works.

## Removal

Remove an entry in the commit that satisfies its `REMOVE WHEN` condition. With a local recipe, remove the recipe and any of its local files in that same commit. Never delete the file when empty, and never remove the overlay wiring or this instruction while the mechanism exists. Keep the file header so the mechanism, discovery path, and removal rule remain visible in Nix source alone.
