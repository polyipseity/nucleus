# Allow and deny list registry

Loaded policy: `.agents/instructions/allow-and-deny-lists.instructions.md`. This file holds the per-instance registry and the exact IDs cited by `# ref:` annotations.

## Instance registry

A new exclusion needs a category id, tier, and `# ref:`.

### Category A: filename-based

| ID | Files | Excluded | Tier | Reason | Verify |
| --- | --- | --- | --- | --- | --- |
| A2 | `repo_policy_pattern.py` | `.gitkeep`, `.gitignore`, `*.schema.json`, `agents/*` | T3 | Infrastructure, not configs | Quarterly |
| A5 | `src/nucleus_gc/gitcache.py` | `index.lock` | T3 | Git invariant | Quarterly |
| A6 | `src/nucleus_test/runner.py` | `lib.nix` | T2 | Test helper excluded from test namespace | File exists |
| A8 | `schema_validation.py` | **Schema definitions:** `*.schema.json`. **External formats (no published schema):** `*/users/*/cursor/*.json`, `*/users/*/iterm2/DynamicProfiles/*.json`, `*/users/*/obsidian/*.json`, `*/users/*/qtpass/*.json`, `*/users/*/rimsort/*.json`, `*/configs/camilladsp/*`, `*/configs/camillagui-backend/*`, `*/users/*/discord-music-rpc/*`, `*/users/*/agents/hooks/*.json`, `*/users/*/agents/skills/*/_meta.json`, `*/configs/litellm/*`, `*/users/*/hermes/plugins/*/plugin.yml`, `*/users/*/claude/plugins/*/.claude-plugin/plugin.json`, `*/users/*/claude/plugins/*/hooks/hooks.json`, `*/users/*/claude/.claude-plugin/marketplace.json`, `*/users/*/vscode/mcp.json`, `*/users/*/vscode/chatLanguageModels*.json`, `*/users/*/pi/litellm-models.json`, `*/users/*/opencode/litellm-provider.json`, `*/users/*/claude/litellm-env.json`, `*/users/*/vscode/litellm-entry.json`, `*/users/*/copilot/litellm-providers.json`, `*/.sops.yaml`. **Tool config:** `.yamllint.yml` (yamllint's own schema rejects `$schema`). **Infrastructure:** `*/vendor/*`, `*/secrets/*`, `*/.github/*` | T3 | Nucleus-owned data: `$schema` required (we write our own). External formats: use published `$schema` when available; never roll our own. Exempt because injected $schema breaks these merged or external formats. | Quarterly |
| A9 | `src/nucleus_check/checks/repo_policy_grep.py` | self-file (basename) | T3 | Self-ref contains literal patterns detected | Quarterly |
| A14 | `repo_policy_pattern.py` | `.envrc` | T3 | The scan walks the whole working tree for this filename because `.envrc` is gitignored and a tracked-file list cannot see it. A repo-local `.envrc` would inject a devShell env into shells at `cd`, the stale GC'd-env failure mode the direnv ban exists to prevent | Quarterly |

### Category B: directory-based

| ID | Files | Excluded | Tier | Reason | Verify |
| --- | --- | --- | --- | --- | --- |
| B1 | `repo_policy_pattern.py` | `vendor/`, `configs/` | T3 | Structural invariants | Quarterly |
| B2 | `code_formatting.py` | `vendor/` | T3 | Speed; secrets by gitignore | Quarterly |
| B3 | `schema_validation.py` | `vendor/` | T3 | Speed; secrets by gitignore + `Tree.gitignored` | Quarterly |
| B6 | `repo_policy_pattern.py`, `repo_policy_data.py` | `vendor/` | T3 | Supplemented by `Tree.gitignored` | Quarterly |
| B7 | `src/nucleus/core/tree.py` | `vendor/` | T3 | Supplemented by `Tree.gitignored` | Quarterly |
| B8 | `repo_policy_pattern.py` | `tests/fixtures/user-registry/` | T3 | The fixture intentionally models host-keyed `homeDirectory` values for MacBook, NixOS, and Windows; its synthetic `/Users/test-user` and `/home/test-user` paths are fixture data rather than machine paths | Quarterly; scoped and full-mode fixture-shape tests |

### Category C: content pattern (grep -v)

| ID | Files | Pattern | Tier | Reason | Verify |
| --- | --- | --- | --- | --- | --- |
| C3 | `src/nucleus_utils/shell.py` | env vars in nix output | T3 | Debug suppression | Quarterly |
| C4 | `code_formatting.py` (packer phase) | `Warning: A checksum of 'none'...` block | T3 | No stable Win11 checksums; `iso_checksum = "none"` is intentional in `src/nucleus_vm/Windows/packer.pkr.hcl` | Quarterly |
| C5 | `repo_policy_pattern.py`, `repo_policy_data.py` | self-file | T3 | Self-ref contains literal patterns | Quarterly |

### Category D: allowlists

| ID | Files | Entry | Tier | Reason | Verify |
| --- | --- | --- | --- | --- | --- |
| D1 | `lockfile_validation.py` | `lfOverlapExceptions`: `astral-sh.ty`, `Windows` | T2 | `astral-sh.ty`: legitimate overlap. `Windows`: host key in `suggestions.vm-setup`, not a package name; overlaps with `suggestions.ollama.Windows` | Error if stale |
| D2 | `lifecycle-allowlist.json` | All entries | T2 | Supply-chain hardening | Error if stale (`repo_policy_data.py`) |
| D3 | `supply-chain-hardening.instructions.md` | Allowlist (cross-ref) | — | External | See that file |
| D4 | `tests/src/nucleus/posix/posix-module-imports-tests.nix` | `hostScopedModules`: `security.nix` | T2 | `security.sudo` is NixOS-only, so the macOS-shared `posix/` aggregator cannot carry `security.nix`; the NixOS host imports it directly | Error if stale (`nix-tests`) |
| D7 | `tests/src/nucleus_packages/package-lists-tests.nix` | `wingetPinExceptions` | T3 | Ids the microsoft/winget-pkgs repository does not carry: msstore ids by design, plus any registry id with no manifest, each warned by the updater every run; verify msstore ids on Windows with `winget show <id> --source msstore` | Quarterly |
| D8 | `tests/src/nucleus_packages/package-lists-tests.nix` | `wingetDscExceptions`: `Valve.SteamCMD` | T2 | The WinGet SteamCMD package installs outside the `steamcmd_install_path` RimSort reads, so `src/nucleus_windows/steamcmd.py` provisions the binary from Valve's CDN instead of a DSC resource (POSIX twin: `nucleus utils configs provision-steamcmd`) | Error if stale (`stale WinGet DSC exceptions`) |

### Category E: upstream workarounds

| ID | Files | Entry | Tier | Reason | Verify |
| --- | --- | --- | --- | --- | --- |
| E1 | `.agents/skills/nucleus-platform/references/upstream-workarounds.md` | All entries (W01-W24) | T3 | Workarounds for upstream limitations; temporary entries re-checked quarterly, permanent entries listed only | Error if a referenced path is missing (`repo_policy_data.py` `_upstream_workarounds`, rule `upstream workaround staleness`, step 13) |
