---
description: "Reference: host vs platform naming layers, decision tree, canonical helpers, SSOT files, and cross-surface identifier mapping. Read on demand when adding services, env vars, config paths, or activation steps."
name: "Host/Platform Naming Reference"
---

# Host/platform naming reference

## Three layers

| Layer | Values | Role |
| ----- | ------ | ---- |
| **Host** | `MacBook`, `NixOS`, `Windows` | Primary lookup key: services, env catalog, config paths, flake attrs, `NUCLEUS_HOST`, user registry maps |
| **Platform** | `macOS`, `NixOS`, `Windows` | OS-family entity; owns `flags` (`darwin`, `posix`, `linux`, `win32`); VM guest `type` |
| **Implementation** | `uname`, `stdenv.isDarwin`, nixpkgs `system` | Boundary only, mapped immediately through the registry |

Data keyed by physical machine identity uses a host key. Data about OS-family semantics or flags uses a platform key. Anything coming from nixpkgs, the kernel, or a third-party API keeps its upstream name and gets mapped at the boundary.

Flags live only in `host-platform-registry.json` under `platforms.<PlatformKey>.flags`, never on host objects, and a host JSON entry references its platform by name (`"platform": "macOS"`). So `services.json` is keyed `hosts.MacBook|NixOS|Windows`, the env catalog `values` keys and `resolveValue` take host names, `src/nucleus_*/configs/` directories use host names, and the flake exposes `darwinConfigurations.MacBook` and `nixosConfigurations.NixOS`. Script prefixes (`macos-`, `nixos-`) and nixpkgs `meta.platforms` stay implementation-bound; do not rename them to host keys. Check step 8 enforces this on the service registry.

## Canonical helpers

| Surface | Host resolution | Platform / flags |
| ------- | --------------- | ---------------- |
| Nix (`host-platform.nix`) | `platformForHost` | `flagsForPlatform`, `flagsForHost` |
| Python (`nucleus/core/platform_.py`) | `current_host()` | none; flags stay in Nix |

POSIX scripts have no host resolver of their own: a Nix caller passes the resolved value in, as `posix/sops.nix` does for the machine age key path.

SSOT: `src/nucleus/config/host-platform-registry.json` for host to platform and platform to flags, `src/nucleus_svc/services.json` for per-service `hosts.*` with its required `platform` field, `src/nucleus/config/env-secrets.nix` for `values.MacBook|NixOS|Windows`.

## Cross-surface identifier mapping

| Surface | Convention | Example |
| ------- | ---------- | ------- |
| Nix/POSIX activation entries (`home.activation.*`, `system.activationScripts.*`) | lowerCamelCase, verb-first (`activation-scripts.instructions.md`) | `macosConfigureFinderSidebar` |
| Nix script filenames | kebab-case, following the repository filename convention | `host-platform.nix` |
| DSC file IDs | `<scope>/<kebab-name>.dsc.yml` | `user/shell.dsc.yml` |
| PowerShell functions/modules | PascalCase `Verb-Noun` with an approved verb | `Assert-NucleusPowerShell`, `Find-NucleusPythonInterpreter` |
| Python apply phases (`src/nucleus_apply/`) | kebab-case phase strings on the run record | `post-apply` |
| Output labels (`src/nucleus/core/output.py`) | `<label>:` kebab-case, one per command or phase | `post-activation-user-jobs:` |

One post-activation job list and three spellings: the `Job` tuple in `src/nucleus_<platform>/post_activation.py`, empty in `src/nucleus_windows/post_activation.py` whose apply already runs as the logged-in user and in `src/nucleus_nixos/post_activation.py` whose activation already runs as root; the `python -m <package> <module> <args...>` argv each job runs as; and the `post-activation-user-jobs:` output label every line reports under. Nothing serialises it: the list is Python, so there is no manifest to read back. The lowerCamelCase rule applies to activation keys only: Python entry names stay kebab-case, PowerShell functions stay PascalCase, and output labels stay kebab-case.

Kept as is: the `config-utils.nix` generated names (`deployWritableSymlink`, `deployReadonly`, `deployMerge`) are not activation keys and stay outside the activation key casing rule.
