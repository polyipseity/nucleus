---
name: writing-lint
description: "Use when human-facing prose needs deterministic readability checks, a per-repository writing-lint config needs migration, or a missing cmudict corpus breaks offline checks."
---

# Writing lint

## Overview

`writing-lint` is a deterministic readability gate for human-facing text. It scores prose with textstat, checks it against seven metric bands, and reports vocabulary, punctuation, and structure rules. It uses a local cmudict corpus and makes no network call. Use `humanizer` for judgement calls this tool cannot make.

The code lives in the `writing_lint/` package beside `main.py`. There are two entry points. The script entry point resolves the pinned dependencies through uv:

```bash
uv run --script <skill-dir>/main.py --mode files path/to/file.md
```

The module entry point needs the same dependencies installed and `<skill-dir>` on `PYTHONPATH`:

```bash
PYTHONPATH=<skill-dir> python -m writing_lint --mode files path/to/file.md
```

The managed interpreter also carries the pinned packages, so `python3 <skill-dir>/main.py` works without uv.

## Quick reference

```bash
uv run --script <skill-dir>/main.py --help
uv run --script <skill-dir>/main.py --check-corpus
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

Markdown prose excludes YAML frontmatter, fenced code blocks, HTML comments, and tables. Inline code, math, link targets, image lines, and table cells leave no reading difficulty. Sentence splitting protects abbreviations such as `e.g.` and decimal points. Python contributes comments and docstrings, not ordinary string literals. Other code files contribute line and block comments. JSON, JSONC, TOML, and YAML contribute prose-valued fields, not keys. Unknown text is read as prose under `--scope all`, with a warning.

## Readability bands

`bands.json` holds three profiles: `commit-message`, `general`, and `technical-docs`. Each profile carries seven thresholds. `bands.schema.json` requires a direction for every metric.

| Metric | Key | Direction |
| --- | --- | --- |
| Flesch reading ease | `flesch` | below the limit is too dense |
| Flesch-Kincaid grade | `fk` | above the limit is too dense |
| Gunning fog | `fog` | above the limit is too dense |
| SMOG | `smog` | above the limit is too dense |
| Coleman-Liau | `cli` | above the limit is too dense |
| Automated readability index | `ari` | above the limit is too dense |
| Dale-Chall | `dale_chall` | above the limit is too dense |

Scores are withheld below 120 words or 8 sentences. SMOG is withheld below 10 sentences even when the other six scores are present. The familiar-word list and syllable overrides in `writing_lint/data/` describe word difficulty without replacing textstat as the scoring engine.

## Writing rules

| Family | Rule | Default trigger |
| --- | --- | --- |
| vocabulary | `ai-filler` | more than 1 filler term |
| vocabulary | `hedge` | more than 2 stacked hedges |
| punctuation | `em-dash` | any em dash |
| punctuation | `rule-of-three` | any forced group of three |
| structure | `long-sentence` | more than 30 words in a sentence |
| structure | `long-paragraph` | more than 120 words in a paragraph |
| structure | `repeated-opening` | a repeated two-word sentence opening |
| structure | `nominalization` | more than 3 nominalizations |

Each rule accepts a `severity` of `off`, `warn`, or `error`, plus a numeric `threshold`. Findings are reported in JSON; a check failure uses exit code 2 and a missing corpus is a check failure.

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

Accepted scopes are `ignore-file` and `ignore-line`. Accepted rules are a rule id, `readability`, or `*`. Both scopes exempt the named finding because the checks are document-level. Invalid markers never suppress anything.

## Configuration

Per-repo config lives at `.agents/skills/writing-lint/config.json` and uses `version: 1`. `config.default.json` carries the shipped bands, thresholds, and severities. Repo settings merge over those defaults, so an unconfigured repository still gets every rule. The schema ships with the skill as `config.schema.json`; unknown config keys and unknown rule ids are rejected. Set `$schema` in the config to that schema's installed path so editors can validate it.

## Corpus

`--check-corpus` verifies that NLTK can find `corpora/cmudict`. A missing corpus exits non-zero and names `NLTK_DATA`. textstat 0.7.13 guards the cmudict lookup but still downloads it on LookupError for English syllable counts (textstat/backend/utils/_get_cmudict.py), so provision the corpus instead of allowing a runtime download.

## Common mistakes

- Pointing `NLTK_DATA` at the corpus archive instead of the directory that contains `corpora/cmudict/`.
- Writing a suppression marker without a reason.
- Adding config keys that the shipped schema does not declare.
- Expecting a repository-local schema file; the schema belongs to the provisioned skill.
- Passing `--mode md` expecting a scope change; use `--scope md`.
- Expecting a code fence to be checked as prose, or a conservative rewrite without `--conservative`.
- Treating `binary-skipped` and `unknown-format` as one warning type.
- Expecting an ambient Python to carry the pinned packages; the managed interpreter does, and the test suite's drift guard compares its versions with the PEP 723 block.
