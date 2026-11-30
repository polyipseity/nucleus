# TEMPORARY nixpkgs overrides
# Mechanism: this file defines the single overlay for any package that must
# differ from the pinned `nixpkgs`, either through pinned `nixpkgs-next` or a
# local recipe under `src/modules/packages/`. Discovery: see
# `.agents/instructions/nixpkgs-overrides.instructions.md` and the
# "Build and validation" bullet in `AGENTS.md`. Removal: delete an entry in the
# same commit that bumps the `nixpkgs` pin far enough to satisfy its removal
# condition. This file and the mechanism stay in the tree even when empty.

# TEMPORARY OVERRIDES
# Each entry pins one package attribute because the pinned nixpkgs cannot
# supply the version or behavior we need. Every entry states its reason, its
# removal condition, and why that source was chosen. An empty file is valid
# and must stay in the tree.
{ nixpkgsNext, ... }:
{
  overlay = _final: prev: {
    # TEMPORARY: pull claude-code from nixpkgs-next while the main pin is behind.
    # REMOVE WHEN: the pinned nixpkgs provides a usable claude-code for all hosts.
    # WHY: Claude Code must be provisioned on macOS, NixOS, and Windows in this slice.
    claude-code = nixpkgsNext.legacyPackages.${prev.stdenv.hostPlatform.system}.claude-code;

    # TEMPORARY: pull opencode from nixpkgs-next while the main pin resolves v1.
    # REMOVE WHEN: the pinned nixpkgs provides opencode >= 2.
    # WHY: OpenCode v2 is required for the harness and plugin contract migration.
    opencode = nixpkgsNext.legacyPackages.${prev.stdenv.hostPlatform.system}.opencode;

    # TEMPORARY: litellm 1.109 adds the first-class `opencode_go` provider, which
    # sends the `x-opencode-session` header OpenCode Go requires; the pinned
    # nixpkgs resolves 1.102.1 and nixpkgs-next 1.108.0; neither has an opencode
    # provider at all, so LiteLLM's `openai/` + api_base route cannot be fixed in config.
    # REMOVE WHEN: the pinned nixpkgs provides litellm >= 1.109; delete this entry,
    # litellm-1.109.nix, and model-cost-map-retry-wait-for-import.patch in the
    # same commit that bumps the pin.
    # WHY a local recipe rather than nixpkgs-next: no nixpkgs branch (unstable,
    # master, or any PR) carries 1.109+, so there is no upstream source to point at.
    # WHY next's python scope: the recipe's proxy extras are absent from the
    # pinned python set, and mixing Python patch versions breaks their imports.
    litellm =
      let
        nextPkgs = nixpkgsNext.legacyPackages.${prev.stdenv.hostPlatform.system};
      in
      nextPkgs.python3Packages.callPackage ./litellm-1.109.nix { };
  };
}
