---
description: "Use when authoring or editing PowerShell files and fixing PSScriptAnalyzer findings."
name: "PowerShell Lint Policy"
applyTo: "**/*.ps1, **/*.psd1"
---

# PowerShell lint rule fixing policy

## Conventions

Functions use approved PascalCase `Verb-Noun` names; collection functions take a collection-indicating singular noun. PowerShell files are limited to the approved bootstrap and guard/handover exceptions; do not add PowerShell modules or paired CLI scripts under `src/platforms/Windows/modules/`. Get/Test/Set bodies stay inline in DSC `PSDscResources/Script` resources; reusable logic belongs in `src/nucleus_windows/`.

Behavioral parameters are `[Parameter(Mandatory)]`. Never auto-derive paths from `$PSScriptRoot`; callers pass explicit roots such as `-RepoRoot`. Remove deprecated parameters rather than keeping them working. Document every mandatory parameter in `.SYNOPSIS` and `.EXAMPLE`.

## Suppression rules

`> $null` discards pipeline output with no annotation. `$null = <expr>` and `[void]<expr>` need `# check-suppress:suppression_doc: <reason>` when a redirect cannot work. `| Out-Null` is banned. No file-scope `[SuppressMessageAttribute]`: it is allowed only where no code path can carry an annotation (function-name wrappers), inside the body before `param()`, with specific rule IDs. No catch-all suppressions; annotate attributes with `# check-suppress:SuppressMessageAttribute: <RuleName> -- <reason>`.

| Method | When | Annotation |
| --- | --- | --- |
| `> $null` | Pipeline output | none |
| `$null = <expr>` | Non-pipeline output, .NET returns | `suppression_doc` |
| `[void]<expr>` | Value-suppressed method call | `suppression_doc` |
| `2>$null` | stderr only | `suppression_doc` |
| `*> $null` | All streams | `suppression_doc` |

## Rule fixes

Triggers, root causes, fixes, and the quick reference table live in `.agents/skills/nucleus-policy/references/pssa-rules.md`. Key constraints: PSSA 1.25.0 flags only eight state-changing verbs (`New`, `Set`, `Remove`, `Reset`, `Stop`, `Restart`, `Start`, `Update`), fixed with `[CmdletBinding(SupportsShouldProcess)]` and `$PSCmdlet.ShouldProcess()`; `PSUseSingularNouns` is never suppressed.

## Adding a new rule policy

Add a `## <RuleName>` section with trigger, root cause, fix, suppression policy, and upstream link, plus a reference-table row in the skill file. Verify against real repo code.
