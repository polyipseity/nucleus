---
description: "Use when implementing or modifying the check and test step-runner framework."
name: "Step-Runner Framework"
applyTo: "src/nucleus/core/steps/**, src/nucleus_check/**, src/nucleus_test/**, tests/src/nucleus/core/steps/**, tests/src/nucleus_check/**, tests/src/nucleus_test/**"
---

# Step-runner framework

`nucleus check` and `nucleus test` both drive `nucleus.core.steps.run` (`src/nucleus/core/steps/runner.py`), one step at a time, and each command fixes its own `Policy`. Every line and child stream carries its source label: `check:` or `test:` at command level, `check[<NN> <step name>]:` or `test[<NN> <step id>]:` for step lines and children, `test[preflight]:` for preflight probes, and `check[prepare]:` for prepare probes. Levels stay inside the F1 message, child text follows the label verbatim, a blank child line is `label:`, and a trailing partial line flushes as `label: <partial>` at EOF. `nucleus check` dispatches in the caller's selection order, emits a labelled skip line as each step is reached, accumulates failures, and does not scale the deadline. `nucleus test` dispatches by number, emits step-labelled `started` and `finished (<duration>)` progress and skip lines as reached, stops at the first failure, scales each step's deadline by its multiplier, and `--quiet` suppresses only its progress lines and passing verdict.

A step is a frozen `Step` in a per-command `Registry`, registered at import so a bad declaration fails loudly. `Registry.register` refuses a number outside 1-99 or already taken, an empty name, an id that is empty when given, carries a digit, or repeats, a non-positive multiplier, and an unknown `requires` token. `nucleus check` fills its table from `src/nucleus_check/checks/__init__.py` and is selected by the step's two-digit position; `nucleus test` calls `register_step(number, step_id, name, run, ...)` from a module under `src/nucleus_test/checks/` and is selected by id.

Declare what the run has to know: `mode` `any`/`full` (reads the whole tree, so a scoped run skips it)/`scoped` (needs the caller's paths), `requires` none|nix|network|sops-machine-key|deployed-host, `tools` the commands the body starts, `prepare` a hook that runs once per run first, and `multiplier` within `scope` on `platform`. A skip names `not-selected`, then the mode, then the unmet token, and never affects the exit code. `--only-steps=` runs an explicitly selected step whatever its mode or prerequisite, and an unknown key is a usage error.

`NUCLEUS_STEP_TIMEOUT` sets the base deadline (600 s, 0 disables) and a body bounds its own children with `context.remaining()`; `nucleus test` also prints a step-labelled start and finish line per runnable step unless `--quiet`. Step output streams live under its label through `Reporter` or `steps.child.run`; hidden protocol and secret children name their reason.

A check step is one module beside `checks/__init__.py`; a numbered `NN-*.sh` left in that directory is a hard error (`src/nucleus_check/discovery.py`). Renumber a step and sweep its references in one commit. A step reads only its context parameter and locals; documented env inputs are the exception. Color lives in shared helpers; raw ANSI, `tput`, and `echo -e` are banned outside them. Step 7 requires inline co-located `$schema` for nucleus JSON/YAML, with A8 exceptions.

Details: `.agents/skills/nucleus-platform/references/step-runner.md`.
