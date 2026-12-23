---
description: "Use when adding or editing agents configuration, skill management, or ClawHub provisioning."
name: "Agents and Skills"
applyTo: "src/nucleus_utils/agents.nix, src/nucleus_utils/cursor.nix, src/nucleus_utils/hermes-agent.nix, src/nucleus_windows/apply.py, src/nucleus_windows/app_shim.py, src/nucleus_windows/setup_bun.py, src/nucleus_windows/setup_pi.py, src/nucleus_windows/superpowers.py, src/nucleus_utils/agents.py, src/nucleus_utils/editors.py, src/nucleus_utils/harness/**, src/users/*/agents/**, src/users/*/cursor/**, src/users/*/hermes/plugins/**, src/users/*/opencode/**, src/users/*/pi/**, src/users/*/srt/**, tests/src/nucleus_utils/harness/harness-bridge-tests.nix"
---

# Agents and skills

`.agents/` holds project assets; `src/users/default/agents/` overlays to writable `~/.agents/` with per-subdir symlinks. Cursor and Pi/opencode bridges link shared rules, agents, prompts, and skills; edit source trees, never deployed directories. Pi extensions come from `desired.json` and the lockfile, never from `~/.pi/agent/npm/`.

Commit MIT, BSD, Apache-2.0, or AGPL skills; never commit proprietary, CC-NC, or GPL-only skills. Those slugs go in `clawhub-skills.json` and are fetched at apply time, marked by `.clawhub/origin.json`. Layered skills use an overlay source directory, never a hardcoded global config path. Installed files are read-only and unlocked before update; ClawHub installs only through bun.

The harness bridge lives in `src/nucleus_utils/harness/` and runs through `nucleus utils`; filters come from `harness-filters.json`, and decisions deny over ask over allow with no allow by omission. Hooks exit 0, wait timeouts are ceilings, commands stay bare names, and queued prompts are consumed before printing. `harness-notify.enable` is master, `harness-approval.enable` gates approvals and safe-delete confirmations, sources race, and drive gates only prompt injection. Sandbox socket spellings and File Provider identity rules are in the reference.

Details: `.agents/skills/nucleus-harness/references/agents-and-skills.md` and the three harness reference files.
