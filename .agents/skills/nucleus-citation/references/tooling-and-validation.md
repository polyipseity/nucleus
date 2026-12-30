---
description: "Use when creating or updating repository tooling, build commands, CI workflows, validation hooks, or authoring instructions about them. Covers detecting the repository's languages, frameworks, runtimes, and package managers from concrete files."
name: "Tooling and Validation"
applyTo: "AGENTS.md, .agents/instructions/**/*.md, opencode.jsonc, .github/workflows/**/*.yml, .github/dependabot.yml, .editorconfig, .gitattributes, prek.toml, src/nucleus_check/**, scripts/prek_hooks.py"
---

# Tooling and validation

Read the tree before writing about it: manifests, lockfiles, lint configs, CI, scripts, editor settings, source layout. Describe a stack as conditional when the repo barely uses it. Take canonical commands from the task-runner configs, scripts, and CI, and name the wrappers briefly instead of listing them.

`AGENTS.md` holds durable conventions, `.instructions.md` holds file-type-scoped rules under a narrow `applyTo`, and `SKILL.md` is an on-demand reference that must not repeat `AGENTS.md`. Change a tooling instruction and the configs beside it in the same pass; take test counts from the current `tests/` tree, not from prose.

GitHub CLI runs noninteractive: `GH_PROMPT_DISABLED=1`, `GH_PAGER=cat`, prefer `--json`/`--jq`, never `gh run watch`.

## Tool availability

No skip-guards. A missing tool fails loudly: provisioning installs it, preflight verifies it and hard-fails. Banned: `command -v <tool> || return 0`, `Get-Command -ErrorAction SilentlyContinue` gating, `Test-Path` skip-guards. Allowed: picking between equivalent tools, `exit 1` in preflight, config-driven optional features. Scope: `scripts/`, `tests/`, `src/nucleus_utils/`, and `src/nucleus_windows/`.

## Check script structure

Check steps are numbered in `src/nucleus_check/checks/__init__.py`, so opening a group means renumbering; test steps are registered by `register_step` under `src/nucleus_test/checks/` and selected by id. A new tool goes into both preflight and provisioning. The check table and each `register_step` call are the source of truth for the fields they declare, and transcribing them into prose only produces a copy that drifts.

A step that resolves `<nixpkgs>` pins it with `NUCLEUS_PINNED_NIXPKGS` prepared from `./src#flakeInputs` before the first nix invocation; the machine's `<nixpkgs>` is never used.

Scoped checks key off `context.has_args` and read the caller's paths from the `paths` parameter or the split `context.shell_paths`, `context.powershell_paths`, `context.packer_paths`, and `context.nix_paths` lists; whole-tree runs read `context.cached_nix_paths`, `context.cached_yaml_paths`, `context.cached_json_paths`, and `context.cached_shell_paths`. A path-scopable step filters what it is given and treats an empty match set as nothing to check. A whole-repo-only step declares `mode full` at registration and the runner reports it `not applicable (mode: full)`.

## Bash baseline guard

Guarded POSIX scripts enforce their bash baseline through `src/nucleus_utils/shell/bash-guard.sh` instead of inline version checks. `scripts/bootstrap.sh` stays bash 3.2 compatible, and every other direct POSIX entry point declares its own floor. A preflight failure names the required version, the running bash, and copy-pastable remediation.

## Linked worktrees

Git keeps hooks in the canonical repository's `.git/hooks`, so a linked worktree has no `hooks` directory of its own and a push from the worktree runs the hook there. Prek resolves the repository from that hook directory, so the pre-push `repo-test` hook gates the canonical checkout's tree rather than the worktree's branch.

`repo-test` is the only hook declared for the `pre-push` stage, so the pre-commit and commit-msg hooks do not run on a push (`prek.toml:8`, `prek.toml:45-46`, `prek.toml:86-88`). Its entry runs `scripts/prek_hooks.py test`, which derives the repository root from the script's own path (`scripts/prek_hooks.py:124`), so the wrapper itself needs no `NUCLEUS_REPO_ROOT`. It forwards the caller's environment to the suite (`scripts/prek_hooks.py:102-112`), though, and `nucleus test` reads `NUCLEUS_REPO_ROOT` first (`src/nucleus_test/cli.py:206`, `src/nucleus/core/repo.py:96`), so exporting it redirects which tree is tested.

Run the test hook from the worktree before pushing, either directly through the wrapper or through prek against the worktree:

- `python scripts/prek_hooks.py test`
- `prek run repo-test --hook-stage pre-push --all-files`

Then push with that hook skipped:

`SKIP=repo-test git push <remote> <branch>`

`SKIP` is prek's compatibility fallback for `PREK_SKIP`, a comma-separated list of hook IDs to skip (<https://prek.j178.dev/reference/environment-variables/#skip>). Skipping `repo-test` skips the entire pre-push gate because it is the only hook declared for that stage, so the hand-run above is the only check that runs.

## Stack specifics

- Nix formatting is treefmt only. No separate `format-nix` hook.
- `nixf-tidy < file` reads stdin; the positional form hangs. Run it before Nix test edits.
- In tests, every deadnix finding is real (lazy evaluation). Remove the binding or force it with `builtins.seq (builtins.deepSeq { ... } null)`. `deepSeq` takes two arguments; one argument is a partial lambda and yields dead assertions.
- Commit validation is commitlint through `prek.toml`, with the upstream type preset. Pre-validate from a temp dir with `bun install`, because bare `bun x` cannot resolve the config's `extends` deps. Remove the temp artifacts afterwards.
- prek installs always and stays idempotent. It refuses an external `core.hooksPath` with exit 2. `repo-check` and `repo-test` carry `require_serial = true` to avoid cache races. `repo-test` runs `nucleus test`, the repository test, including the `pytest` step; the workflow's early direct `pytest` step is a pre-provision subset rather than `nucleus test`. Warm the cache from the git real path, not a symlink, since those use different cache databases. Never `treefmt --no-cache`. Subagents never commit or push.
- No new checks or tests go into `ci.yml`; route them into the repo check or test steps.

Validate every changed file type, and cite a source inline for any identifier nothing validates. When no runnable validation exists, say so and name the files needed.
