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
uv run --script <skill-dir>/main.py --mode migrate-config --config .agents/skills/writing-lint/config.json --output <destination>
```

`--help` is the source of truth for the modes available in the installed skill.

## Modes

| Mode | Purpose |
| --- | --- |
| `files` | Check named files. |
| `stdin` | Check text read from standard input. |
| `sweep` | Walk a repository, defaulting to Markdown and code. `--mode md` narrows and `--mode all` widens the set; `--ext` adds extensions. |
| `diff` | Check changed lines in a commit range. |
| `autofix` | Apply mechanical fixes; conservative rewrites need an explicit flag. |
| `migrate-config` | Upgrade a version 0 or versionless config to version 1. |

## Suppressions

The suppression marker is `agents-skill-writing-lint:`. Example: `<!-- agents-skill-writing-lint: ignore-line[rule]: reason -->`. A suppression without a reason is itself a finding.

## Configuration

Per-repo config lives at `.agents/skills/writing-lint/config.json` and uses `version: 1`. The schema ships with the skill as `config.schema.json`; unknown config keys are rejected. Set `$schema` in the config to that schema's installed path so editors can validate it.

## Corpus

`--check-corpus` verifies that NLTK can find `corpora/cmudict`. A missing corpus exits non-zero and names `NLTK_DATA`. textstat calls `nltk.download('cmudict', quiet=True)` for English syllable counts (textstat 0.7.10, `textstat/backend/utils/_get_cmudict.py`), so provision the corpus instead of allowing a runtime download.

## Common mistakes

- Pointing `NLTK_DATA` at the corpus archive instead of the directory that contains `corpora/cmudict/`.
- Writing a suppression marker without a reason.
- Adding config keys that the shipped schema does not declare.
- Expecting a repository-local schema file; the schema belongs to the provisioned skill.
