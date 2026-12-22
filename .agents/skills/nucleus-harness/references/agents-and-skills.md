---
description: "Use when adding or editing agents configuration, skill management, or ClawHub provisioning."
name: "Agents and Skills"
applyTo: "src/nucleus_utils/agents.nix, src/nucleus_utils/cursor.nix, src/nucleus_utils/hermes-agent.nix, src/nucleus_windows/apply.py, src/nucleus_windows/app_shim.py, src/nucleus_windows/setup_bun.py, src/nucleus_windows/setup_pi.py, src/nucleus_windows/superpowers.py, src/nucleus_utils/agents.py, src/nucleus_utils/editors.py, src/nucleus_utils/harness/**, src/users/*/agents/**, src/users/*/cursor/**, src/users/*/hermes/plugins/**, src/users/*/opencode/**, src/users/*/pi/**, src/users/*/srt/**, tests/src/nucleus_utils/harness/harness-bridge-tests.nix"
---

# Agents and skills

`.agents/` holds project instructions, prompts, and skills. `src/users/default/agents/` overlays to `~/.agents/`, with per-user overrides under `src/users/<user>/agents/`. Edit source, never `~/.agents/`; that directory is writable with per-subdir symlinks, not one whole-directory symlink.

`symlinkCursorConfig` in `src/nucleus_utils/agents.nix` and `src/nucleus_utils/editors.py` links shared content into `~/.cursor/`; `.md` instructions reach `~/.cursor/rules/` as `.mdc`. Shared rules live in `src/users/default/agents/`, Cursor JSON in `src/users/default/cursor/`, GUI settings in app settings. Pi and opencode bridges (`symlinkPiAgentConfig` / `symlinkAgentConfig`, with Windows declarations in `src/nucleus_windows/link_declarations.py`) deploy to `~/.pi/agent/` and `~/.config/opencode/` (Windows `%USERPROFILE%\.config\opencode\`), resolving sources through `resolve_user_config_file`. Pi extensions come from the `pi` entry in `src/nucleus_packages/desired.json` pinned by the lockfile and recorded in `~/.pi/agent/settings.json`; never list `~/.pi/agent/npm/` (`node_modules`).

Workspace-scoped skills belong to project scope, in `.agents/skills/<name>/`. A workspace scope is a property of the repository checkout, so its skills travel with the project and are read directly from that tree. User-scoped skills stay in `src/users/default/agents/skills/<name>/` and deploy through the per-user overlay; personal skills that must follow the user across repositories stay there. Do not place a workspace-scoped skill in the user overlay and do not link a user-scoped personal skill into `.agents/`.

Commit MIT, BSD, Apache-2.0, and AGPL skills to `src/users/default/agents/skills/<name>/`. Never commit proprietary, CC-NC, or GPL-only skills; list the slug in `src/users/default/agents/clawhub-skills.json` and let `nucleus utils skills clawhub` fetch it at apply time. `.clawhub/origin.json` marks fetched downloads and stale removal touches only those directories; a slug matching a bundled symlink warns and skips. Layered skills use an extra source directory accepted by `nucleus utils skills committed` for the superpowers `skills/` tree, resolved from the overlay's `skills` entry, never a hardcoded global config path.

Installed files are read-only and unlocked before update on POSIX (`chmod -R a-w` / `u+w`) and Windows (`FileAttributes.ReadOnly`), and secret files add `$restrictAcl` (`icacls /inheritance:r /grant:r`).

ClawHub installs through bun only: absent from nixpkgs, cargo-binstall, WinGet, and Scoop. POSIX `nucleus packages install-bun-packages` in `src/nucleus_utils/agents.nix` prepends `~/.bun/bin` and persists `~/.bun/install/global/package.json`; Windows `src/nucleus_windows/setup_bun.py` installs the `bun` desired list into the same file after WinGet DSC and before skill syncs.

Authoring rules:

- Sync functions must not install ClawHub; provisioning belongs to `installBunPackages` and `src/nucleus_windows/setup_bun.py`.
- Skill sync is best-effort: warn on failure, continue.
- Package lists are sorted alphabetically.

Harness bridge and sandbox detail lives in `harness-bridge.md`; capability lookup in `harness-adapters.md`; capability status in `harness-capabilities.md`.
