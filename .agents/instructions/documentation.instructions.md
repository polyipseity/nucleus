---
description: "Use when editing infrastructure code, data files, or MANUAL.md."
name: "Documentation Standards"
applyTo: "src/**/*.nix, src/**/*.py, src/**/*.ps1, src/**/*.json, src/**/*.jsonc, src/**/*.yml, src/nucleus_windows/host/**/*.yml, src/nucleus_*/host/MANUAL.md, scripts/**, src/nucleus_utils/**"
alwaysApply: true
---

# Documentation standards

Document WHY with `# WHY: <reason>`; no backwards compatibility and no em dash in repo prose. Avoid filler words such as additionally, crucial, pivotal, robust, seamless, delve, showcase, leverage, and in order to. Check for line-pinned tests with `grep -rl '<file>' tests/` before editing text. Delete wrong or stale comments and docs, never move a shebang, and name the source of truth.

## Manuals

**Human motivation** is the test for every `src/nucleus_*/host/MANUAL.md` line: name the human action, permission, or host-only decision that cannot be automated, assume implicit context, prefer fewer lines, and omit everything else. Keep each item one imperative sentence and omit transcripts, command output, and statements about what nucleus automates.

Use sentence-case labels, `.yml` YAML, deterministic JSON, and valid frontmatter; edit both `commit-staged.prompt.md` copies; never add `.github/copilot-instructions.md`.

Per-file rules: `.agents/skills/nucleus-citation/references/documentation.md`; source rules: `citation-quality.md` in the same skill.
