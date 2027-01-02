# TEMPORARY nixpkgs overrides
# Mechanism: this file defines the single overlay for any package that must
# differ from the pinned `nixpkgs`, either through pinned `nixpkgs-next` or a
# local recipe under `src/nucleus_packages/`. Discovery: see
# `.agents/instructions/nixpkgs-overrides.instructions.md` and the
# "Build and validation" bullet in `AGENTS.md`. Removal: delete an entry in the
# same commit that bumps the `nixpkgs` pin far enough to satisfy its removal
# condition. This file and the mechanism stay in the tree even when empty.

# sccache: pinned nixpkgs version 0.18.0
# The pinned nixpkgs `pkgs/by-name/sc/sccache/package.nix` provides the version POSIX
# provisions, so no override is needed. The GC stop-server text match covers this
# version and the 0.19.0 Windows WinGet pin.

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
    # WHY: Claude Code must be provisioned on macOS, NixOS, and Windows, and the
    # pinned nixpkgs claude-code is behind.
    claude-code = nixpkgsNext.legacyPackages.${prev.stdenv.hostPlatform.system}.claude-code;

    # TEMPORARY: pull opencode from nixpkgs-next while the main pin resolves v1.
    # REMOVE WHEN: the pinned nixpkgs provides opencode >= 2.
    # WHY: OpenCode v2 (plugin contract 2.3.0) is required by the harness notify
    # and prompt-tools plugins.
    opencode = nixpkgsNext.legacyPackages.${prev.stdenv.hostPlatform.system}.opencode;

    # TEMPORARY: pull pi-coding-agent from nixpkgs-next for the 1.5.2 bump.
    # REMOVE WHEN: the pinned nixpkgs provides pi-coding-agent >= 1.5.2.
    # WHY: POSIX and Windows both provision pi 1.5.2; the pinned nixpkgs lags
    # behind and nixpkgs-next (nixos-unstable, d5cc6833999746cffdfe0598f7bc801a57b887a9)
    # carries 1.5.2.
    pi-coding-agent = nixpkgsNext.legacyPackages.${prev.stdenv.hostPlatform.system}.pi-coding-agent;

    # TEMPORARY: pull bun from nixpkgs-next while the pinned nixpkgs is below
    # the bootstrap check minimum.
    # REMOVE WHEN: the pinned nixpkgs provides bun >= 1.4.4.
    # WHY: the bootstrap check pin is 1.4.4 and the pinned nixpkgs provides 1.4.2.
    bun = nixpkgsNext.legacyPackages.${prev.stdenv.hostPlatform.system}.bun;

    # TEMPORARY: pull packer from nixpkgs-next while the pinned nixpkgs is below
    # the bootstrap check minimum.
    # REMOVE WHEN: the pinned nixpkgs provides packer >= 1.16.0.
    # WHY: the bootstrap check pin is 1.16.0 and the pinned nixpkgs provides 1.15.4.
    # WHY allowUnfree: packer is BSL-11, and the nixpkgs-next legacyPackages view
    # carries no config policy, so the import must set allowUnfree for it.
    packer =
      let
        nextPkgs = import nixpkgsNext {
          system = prev.stdenv.hostPlatform.system;
          config.allowUnfree = true;
        };
      in
      nextPkgs.packer;

    # TEMPORARY: pull PowerShell from nixpkgs-next while the pinned nixpkgs is
    # below the bootstrap check minimum.
    # REMOVE WHEN: the pinned nixpkgs provides powershell >= 7.6.9.
    # WHY: the bootstrap check pin is 7.6.9.0 (matching winget.Microsoft.PowerShell
    # in src/lockfiles/lockfile.json) and the pinned nixpkgs provides 7.6.6.
    powershell = nixpkgsNext.legacyPackages.${prev.stdenv.hostPlatform.system}.powershell;

    # TEMPORARY: skip openapv check phase on loaded CI runners.
    # REMOVE WHEN: openapv's check phase passes reliably under the CI system
    # config build closure (no decode_qp_C timeout on 4-vCPU ubuntu runners).
    # WHY: at 467b0cf4 ubuntu step 4 hit CTest timeout in decode_qp_C (1/16
    # failed) while 1783 derivations built concurrently; the failure is
    # load-induced, not a functional regression in the package.
    openapv = prev.openapv.overrideAttrs (_: {
      doCheck = false;
    });

    # TEMPORARY: R 4.6.1 cannot be checked on aarch64-darwin.
    # REMOVE WHEN: cache.nixos.org serves R-4.6.1 for aarch64-darwin, or the upstream suite passes.
    # WHY: the store path is uncached, so R builds locally and its own reg-encodings.R check aborts apply at
    # nchar(short_error(call. = FALSE)) == 101L. Linux keeps its checks.
    R =
      if prev.stdenv.hostPlatform.isDarwin then
        prev.R.overrideAttrs (_: {
          doCheck = false;
        })
      else
        prev.R;

    # TEMPORARY: litellm 1.109 adds the first-class `opencode_go` provider; the
    # pinned nixpkgs resolves 1.102.1 and nixpkgs-next 1.108.0, and neither has
    # an opencode provider at all, so LiteLLM's `openai/` + api_base route cannot
    # be fixed in config.
    # REMOVE WHEN: the pinned nixpkgs provides litellm >= 1.109; delete this entry,
    # litellm-1.109.nix, and model-cost-map-retry-wait-for-import.patch in the
    # same commit that bumps the pin.
    # WHY a local recipe rather than nixpkgs-next: no nixpkgs branch (unstable,
    # master, or any PR) carries 1.109+, so there is no upstream source to point at.
    # WHY next's python scope: the recipe's proxy extras are absent from the
    # pinned python set, and mixing Python patch versions breaks their imports.
    # WHY merge proxy extras: the litellm daemon runs as a proxy; without
    # proxy/extra_proxy/proxy-runtime deps it crashes on startup (missing
    # websockets/uvicorn/fastapi).
    # WHY stripExclude on Darwin: Darwin strip inflates .ico/.cur files to
    # hundreds of MB, so exclude them until https://github.com/NixOS/nixpkgs/pull/539458 lands.
    litellm =
      let
        nextPkgs = nixpkgsNext.legacyPackages.${prev.stdenv.hostPlatform.system};
        litellmPkg = nextPkgs.python3Packages.callPackage ./litellm-1.109.nix { };
      in
      nextPkgs.python3Packages.toPythonApplication (
        litellmPkg.overridePythonAttrs (
          oldAttrs:
          {
            dependencies =
              (oldAttrs.dependencies or [ ])
              ++ litellmPkg.optional-dependencies.proxy
              ++ litellmPkg.optional-dependencies.extra_proxy
              ++ litellmPkg.optional-dependencies.proxy-runtime;
          }
          // prev.lib.optionalAttrs prev.stdenv.hostPlatform.isDarwin {
            stripExclude = (oldAttrs.stripExclude or [ ]) ++ [
              "*.ico"
              "*.cur"
            ];
          }
        )
      );

    # TEMPORARY: pinned nixpkgs has no rv package.
    # REMOVE WHEN: pinned nixpkgs provides rv (remove this entry and rv.nix
    # together) or pinned Rust supports std::fs::set_times (drop only the
    # rustPlatform argument).
    # WHY: rv is provisioned on macOS and NixOS so every apply can sync the R
    # project; Windows uses WinGet A2-Ai.rv.
    # WHY: pinned Rust 1.98 lacks std::fs::set_times used by rv 0.24, so the
    # newer compiler from nixpkgs-next is used.
    rv = prev.callPackage ./rv.nix {
      rustPlatform = nixpkgsNext.legacyPackages.${prev.stdenv.hostPlatform.system}.rustPlatform;
    };
  };
}
