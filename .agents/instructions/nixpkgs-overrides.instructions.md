---
description: "Use when any package must differ from the pinned nixpkgs, whether from nixpkgs-next or a local recipe."
name: "Temporary nixpkgs Overrides"
applyTo: "src/flake.nix, src/modules/packages/nixpkgs-overrides.nix, src/modules/packages/*.nix"
---

# Temporary nixpkgs overrides

`src/modules/packages/nixpkgs-overrides.nix` is the only source for any package that must differ from the pinned `nixpkgs`. That covers packages from pinned `nixpkgs-next` and packages built from a local recipe in `src/modules/packages/`. The mechanism stays when the file has no entries.

## Entry shapes

Add one entry per package attribute, applied through the shared overlay in `src/flake.nix`. Do not override packages anywhere else.

- From `nixpkgs-next`: `pkg = nixpkgsNext.legacyPackages.${prev.stdenv.hostPlatform.system}.pkg;`, when the required version exists there.
- Local recipe: `pkg = prev.callPackage ./pkg.nix { };`, when no pinned input carries the version or behavior we need. Keep the recipe and any `./` files it reads beside `nixpkgs-overrides.nix`.

Both shapes require all three markers next to the entry: `# TEMPORARY:` (why now), `# REMOVE WHEN:` (the concrete condition), and `# WHY:` (why this source rather than the pinned `nixpkgs`; for a local recipe, why neither pin works).

Remove an entry in the commit that satisfies its `REMOVE WHEN` condition, including its local recipe and copied patch files. Never delete the file, the overlay wiring, or this instruction while the mechanism exists. Keep the file header intact.

Details: `.agents/skills/nucleus-platform/references/nixpkgs-overrides.md`.
