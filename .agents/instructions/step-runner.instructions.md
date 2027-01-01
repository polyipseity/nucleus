---
description: "Use when implementing or modifying the check and test step-runner framework."
name: "Step-Runner Framework"
applyTo: "src/nucleus/core/steps/**, src/nucleus_check/**, src/nucleus_test/**, tests/src/nucleus/core/steps/**, tests/src/nucleus_check/**, tests/src/nucleus_test/**"
---

# Step-runner framework

`nucleus check` and `nucleus test` drive `nucleus.core.steps.run` (`src/nucleus/core/steps/runner.py`), one step at a time, each with its own `Policy`. Every line and child stream carries a source label: command-level `check:`/`test:`, step `check[<NN> <step name>]:`/`test[<NN> <step name>]:`, and prepare probes `check[prepare]:`/`test[prepare]:`, with levels inside the F1 message and child text verbatim. `nucleus check` dispatches in caller selection order, emits a skip line as each step is reached, accumulates failures, and does not scale deadlines. `nucleus test` dispatches by number, emits step-labelled progress and skip lines, stops at the first failure, scales each step's deadline by its multiplier, and `--quiet` suppresses only its progress lines and passing verdict.

A step is a frozen `Step` in a per-command `Registry`, registered at import so a bad declaration fails loudly. Every step's id is kebab case and its name a lower-case display name; labels print the name and selection uses the id. `Registry.register` refuses a duplicate or out-of-range number (1-99), empty or Title Case name, reused, non-kebab, or digit-bearing id, non-positive multiplier, and unknown `requires` token. `nucleus check` fills its table from `src/nucleus_check/checks/__init__.py` and selects by two-digit position; `nucleus test` calls `register_step(number, step_id, name, run, ...)` from a module under `src/nucleus_test/checks/` and selects by id.

Declare what a run needs: `mode` `any`/`full`/`scoped`, `requires` none|nix|network|sops-machine-key|deployed-host, `tools`, `prepare`, and `multiplier` within `scope` on `platform`. A skip names `not-selected`, then mode, then the unmet token and never affects exit status. `--only-steps=` runs an explicit selection whatever its mode or prerequisite; an unknown key is a usage error.

`NUCLEUS_STEP_TIMEOUT` sets the base deadline (600 s, 0 disables); bodies bound children with `context.remaining()`. Step output streams live under its label through `Reporter` or `steps.child.run`, and hidden protocol/secret children name their reason. A check step is one module beside `checks/__init__.py`; a numbered `NN-*.sh` left there is a hard error (`src/nucleus_check/discovery.py`). Renumbering sweeps references in one commit. A step reads only its context and documented env inputs; color lives in shared helpers. Step 7 requires inline co-located `$schema` for nucleus JSON/YAML, with A8 exceptions.

Details: `.agents/skills/nucleus-platform/references/step-runner.md`.
