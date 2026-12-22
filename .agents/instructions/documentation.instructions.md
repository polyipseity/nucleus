---
description: "Use when editing infrastructure code, data files, or MANUAL.md."
name: "Documentation Standards"
applyTo: "src/**/*.nix, src/**/*.py, src/**/*.ps1, src/**/*.json, src/**/*.jsonc, src/**/*.yml, src/nucleus_windows/host/**/*.yml, src/nucleus_*/host/MANUAL.md, scripts/**, src/nucleus_utils/**"
alwaysApply: true
---

# Documentation standards

Document WHY with `# WHY: <reason>`; no backwards compatibility and no em dash in repo prose. Avoid additionally, crucial, pivotal, robust, seamless, comprehensive, delve, showcase, leverage, in order to, and it is important to note. Check for line-pinned tests with `grep -rl '<file>' tests/` before editing text. Delete wrong or stale comments and docs, never move a shebang, and name the source of truth instead of mirroring code paths or fields.

Sentence-case user-facing labels; YAML uses `.yml` except required `.sops.yaml`. Deterministic JSON is byte-stable: case-sensitive sorted keys, sorted set arrays, one trailing newline, 2-space indent, compact empty objects and arrays, via `toSortedJSON` (Nix) or `src/nucleus/core/jsonio.py` (Python). `.instructions.md` and `.prompt.md` need valid frontmatter; edit `commit-staged.prompt.md` in both locations together; never add `.github/copilot-instructions.md`.

Per-file comment, MANUAL, markdown, and citation rules: `.agents/skills/nucleus-citation/references/documentation.md`; source rules: `citation-quality.md` in the same skill.
