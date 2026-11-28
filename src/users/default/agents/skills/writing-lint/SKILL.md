---
name: writing-lint
description: "Use when human-facing prose needs deterministic readability checks, a per-repository writing-lint config needs migration, or a missing cmudict corpus breaks offline checks."
---

# Writing lint

## Overview

`writing-lint` is a deterministic readability gate for human-facing text. It runs as one PEP 723 Python script through `uv` and uses only a local corpus. Use `humanizer` for judgement calls this tool cannot make.

## Quick reference

```bash
uv run --script <skill-dir>/main.py --help
uv run --script <skill-dir>/main.py --check-corpus
uv run --script <skill-dir>/main.py --mode files path/to/file.md
uv run --script <skill-dir>/main.py --mode stdin --as .md < text.txt
uv run --script <skill-dir>/main.py --mode sweep --scope all --ext .rst .
uv run --script <skill-dir>/main.py --mode diff --profile commit-message < changes.diff
uv run --script <skill-dir>/main.py --mode autofix path/to/file.md
uv run --script <skill-dir>/main.py --mode autofix --conservative path/to/file.md
uv run --script <skill-dir>/main.py --mode migrate-config --config .agents/skills/writing-lint/config.json --output <destination>
```

`--help` is the source of truth for flags in the installed skill. Every check writes deterministic JSON to stdout, or to `--output`. Checking needs the corpus described below.

## Modes

| Mode | Purpose |
| --- | --- |
| `files` | Check named paths, using each file's extension for extraction. |
| `stdin` | Check standard input; `--as` names the virtual extension, default `.md`. |
| `sweep` | Walk named roots, defaulting to the current directory. |
| `diff` | Read a unified diff from stdin and check added lines only. `+++ b/path` names the file; `+++` headers, context, and removed lines are ignored. No git command runs inside the tool. |
| `autofix` | Rewrite named paths or roots in place. Add `--conservative` to permit rewrites. |
| `migrate-config` | Upgrade a version 0 or versionless config to version 1. |

## Scope and extraction

`--scope` selects the `sweep` and `autofix` file set: `md` (Markdown), `md+code` (default), or `all` (Markdown, code, and data). `--ext` is repeatable and adds an extension to the selected set. Explicit `files` and `autofix` paths are always read.

Markdown prose excludes YAML frontmatter, fenced code blocks, HTML comments, and tables. Python contributes comments and docstrings, not ordinary string literals. Other code files contribute line and block comments. JSON, JSONC, TOML, and YAML contribute prose-valued fields, not keys. Unknown text is read as prose under `--scope all`, with a warning.

## Warnings

Warnings are separate from findings, and each warning has a `kind`.

| Kind | Meaning |
| --- | --- |
| `binary-skipped` | Bytes contain NUL or invalid UTF-8. The file is skipped, not analyzed. |
| `unknown-format` | Readable text with no known parser. It is swept as plain prose. |

## Autofix tiers

Mechanical fixes always run: strip trailing whitespace, collapse repeated inner spaces, sentence-case headings, normalize Markdown list markers to `-`, and unwrap hard-wrapped prose paragraphs. Conservative rewrites run only with `--conservative`: substitute flagged verbose phrases and split a long sentence at a comma before `and`, `but`, `so`, or `yet`. A second pass makes no changes. Text that needs judgement is reported as a finding and is never rewritten.

## Suppressions

The suppression marker is `agents-skill-writing-lint:`. Example: `<!-- agents-skill-writing-lint: ignore-file[readability]: owner approval -->`. A suppression without a reason is itself a finding.

Accepted scopes are `ignore-file` and `ignore-line`, and accepted rules are `readability` or `*`. Both scopes exempt the file's readability finding because the readability check is document-level, not line-level. Invalid markers never suppress anything.

## Configuration

Per-repo config lives at `.agents/skills/writing-lint/config.json` and uses `version: 1`. The schema ships with the skill as `config.schema.json`; unknown config keys are rejected. Set `$schema` in the config to that schema's installed path so editors can validate it.

## Corpus

`--check-corpus` verifies that NLTK can find `corpora/cmudict`. A missing corpus exits non-zero and names `NLTK_DATA`. textstat calls `nltk.download('cmudict', quiet=True)` for English syllable counts (textstat 0.7.10, `textstat/backend/utils/_get_cmudict.py`), so provision the corpus instead of allowing a runtime download.

## Common mistakes

- Pointing `NLTK_DATA` at the corpus archive instead of the directory that contains `corpora/cmudict/`.
- Writing a suppression marker without a reason.
- Adding config keys that the shipped schema does not declare.
- Expecting a repository-local schema file; the schema belongs to the provisioned skill.
- Passing `--mode md` expecting a scope change; use `--scope md`.
- Expecting a code fence to be checked as prose, or a conservative rewrite without `--conservative`.
- Treating `binary-skipped` and `unknown-format` as one warning type.
