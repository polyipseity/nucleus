---
description: "Use when authoring or editing code comment annotations in this repo."
name: "Comment Annotations"
applyTo: "scripts/**, src/**, tests/**"
---

# Comment annotations

Grammar for sh, zsh, ps1, nix, dsc.yml, hcl, and md: `# <prefix>: <reason>` or `# <prefix>: <subject> -- <reason>`. `--` is the only separator, never an em dash; `method N` is lowercase. A trailing annotation swallows the rest of the line. `reason:` is gone except in shellcheck directives.

| Prefix | Cat | Plain | Subject |
| --- | --- | --- | --- |
| `check-suppress:<id>` | 1 | `# check-suppress:suppression_doc: grep no-match exit 1 is expected here` | `# check-suppress:embedded-content: exception 3 (C# interop, <=25 lines) -- P/Invoke classes stay inline` |
| `ref` | 4 | `# ref: allow-and-deny-lists.instructions.md#A9` | `# ref: ...#A9 -- self-file basenames` |
| `WHY` / `TODO` | 4 | `# WHY: <reason>` / `# TODO: <text>` | not used |

Categories 1 and 2 are machine-parsed and each registry row names its consumer. Categories 3 and 4 are not machine-parsed.

## Category 1: tool-enforced

| Family | Check id | Consumer |
| --- | --- | --- |
| `# check-suppress:embedded-content: <why>` | `embedded-content` | step 13 `.ps1` + `.sh` |
| `# check-suppress:config-method: <why>` | `config-method` | step 12 `.ps1` + `.sh` |
| `# check-suppress:message_wording: <why>` | `message_wording` | `src/nucleus_check/checks/repo_policy_pattern.py` |
| `# check-suppress:SuppressMessageAttribute: <rule> -- <just>` | `SuppressMessageAttribute` | step 11 `Get-UndocSuppViolation` |
| `# check-suppress:suppression_doc: <just>` | `suppression_doc` | step 11 regex |
| `# check-suppress:packer_validate: ...` | `packer_validate` | `src/nucleus_check/checks/code_formatting.py` |
| `\|\| true` / `$null =` / `[void]` | `suppression_doc` | step 11 (`tests/` exempt) |

`|| true`, `$null =`, and `[void]` are suppression patterns, not rationale. Justify each with `# check-suppress:suppression_doc:`, never `# WHY:`. Count annotations in code only (`*.ps1`, `*.sh`, `*.nix`, `*.zsh`), not in comments.

## Category 2: tool-fixed

`# shellcheck disable=SCxxxx` and `# shellcheck source=` with `# reason:` go to shellcheck; `[SuppressMessageAttribute('Rule','')]` to PSScriptAnalyzer; `# >>> begin nucleus-managed: <subject> >>>` and `# <<< end ... <<<` to the managing script; `<!-- markdownlint-disable ... -->` to markdownlint config only.

## Categories 3 and 4

Cat 3 covers dividers and DSC headers. Cat 4 covers `# ref: <target> -- <just>`, `# WHY: <reason>`, and `# TODO: <text>`. In DSC YAML, `# Source:`, `# See:`, and `# Cross-reference:` are wrong; use `# ref:`. `# WHY:` explains a non-obvious decision, never a suppression, tool marker, reference, or TODO. `# ref:` cites policy, a dependency, or a source of truth.

A new tool-enforced marker needs its check id and machine consumer registered before first use. Registered ids: `suppression_doc` (step 11), `SuppressMessageAttribute` (step 11), `packer_validate` (`src/nucleus_check/checks/code_formatting.py`), `embedded-content` (step 13), `config-method` (step 12), `message_wording` (`src/nucleus_check/checks/repo_policy_pattern.py`).

## Enforcement

Wired: `iso_checksum = "none"` without `packer_validate:` (step 1), and bare `|| true`, `$null =`, `[void]`, `2>$null`, or `-ErrorAction SilentlyContinue` in production code (step 11, `tests/` exempt). Review-only: `# WHY` or `# TODO` without a colon, `# undoc-supp:`, bare `Inline by embedded-content`, capitalised `# Method`, an em dash after `# check-suppress:` or `# ref:`, `reason:` in `# ref:`, and `# Source:` or `# See:` in DSC YAML.
