---
description: "Use when implementing or modifying the check and test step-runner framework."
name: "Step-Runner Framework"
applyTo: "src/nucleus/core/steps/**, src/nucleus_check/**, src/nucleus_test/**, tests/src/nucleus/core/steps/**, tests/src/nucleus_check/**, tests/src/nucleus_test/**"
---

# Step-runner framework

`nucleus check` and `nucleus test` both drive `nucleus.core.steps.run` (`src/nucleus/core/steps/runner.py`), one step at a time in process. Each command owns a `Registry` and passes a `Policy`: `check` uses `Reporter("check")` with `Order.SELECTED`, `fail_fast=False` unless `--fail-fast`, `progress=False`, `quiet=False`, `bound_return=True`, and `scale_timeout=False`; `test` uses `Reporter("test")` with `Order.NUMBER`, `fail_fast=True` unless `--no-fail-fast`, `progress=True`, `quiet` from `--quiet`, `bound_return=False`, and `scale_timeout=True`.

## Registration

A step is a frozen `Step` in a per-command `Registry` (`registry.py`), registered at import so a bad declaration fails loudly. `Step` fields: `number`, `name`, `run`, optional `id`, `mode` (`any`/`full`/`scoped`), `requires` tokens (`deployed-host`, `network`, `nix`, `sops-machine-key`; the test registry accepts `nix` and `sops-machine-key`), `multiplier`, `scope` (`any`/`posix`/`windows`/`darwin`/`linux`), `platform` (`Host` or `None`), `tools`, and `prepare`. `Registry.register` refuses a number outside 1-99, an empty name, a non-empty id that carries a digit, a non-positive multiplier, an unknown `requires` token, and a reused number or id.

`nucleus check` names a step by its two-digit number; its table is `_STEPS` in `src/nucleus_check/checks/__init__.py`, and a numbered `NN-*.sh` left beside that module is a hard error (`src/nucleus_check/discovery.py`). `nucleus test` calls `register_step(number, step_id, name, run, *, mode, requires, multiplier, tools, prepare)` from a module under `src/nucleus_test/checks/` and selects by id. Each check table entry or `register_step` call is the source of truth for the fields it declares; renumbering a step sweeps its references in one commit. `--list-steps` prints check numbers and names, or test ids.

## Selection, skip states, and dispatch

Both CLIs split their comma-separated `--only-steps` values; `select` collapses repeats, keeps the caller's order, and raises `UsageError` listing known keys for an unknown key. With `--only-steps`, selected steps run regardless of mode or prerequisite and the rest are `not-selected`; an empty selection runs nothing. Otherwise `skip_states` gives each step its state: `not applicable (mode: full)` for a whole-tree step in a scoped run, `not applicable (mode: scoped)` for a scoped step in a whole-tree run, or `not applicable (requires: <token>)` for the first unmet token. A skipped step prints a dash row and never affects the exit code.

`check` dispatches in selection order and its scope is set by `--scoped`, named paths, or `--full`. `test` takes no positional paths and dispatches by step number. Each skipped step emits a labelled F1 line (`not applicable (<reason>)` or `not-selected`) with a dash row when it is reached, and `test` prints step-labelled `started` and `finished (<duration>)` lines for runnable steps unless `--quiet`. `--fail-fast` stops at the first failed step; `test` ends with the failed row and failure line and exits 1 without a summary, while `check` accumulates by default.

## Preflight, prepare, and deadlines

`nucleus test` runs `preflight` before dispatch: every tool declared by a runnable step must resolve through `shutil.which`, `git` is always required, and the interpreter (`sys.executable`) must import `yaml`; a missing item raises `RunnerError`. Each registered step's `prepare(repo_root)` runs once per run before dispatch, skipped when a host capability (`nix`) is unmet but not for a preparable prerequisite such as the machine age key: step `system-config-eval`'s `provision_ci_sops` runs under `CI` to create a throwaway key and placeholder secret. A prepare hook returning non-zero fails the run.

`NUCLEUS_STEP_TIMEOUT` sets the base deadline in whole seconds (default 600; `0` disables; a malformed value exits 2). `execute.effective_timeout` scales the base by the step's multiplier when `scale_timeout` is set (`test`), never in `check`, and rounds to at least one second. The context carries the monotonic `deadline`, and `context.remaining()` returns the seconds left or `None`; a child started through `steps.child.run` streams live under `context.label` through `stream.run` with that timeout, so a stalled child times out as `TimeoutError`. An overrun fails the step with `step NN exceeded its <timeout>s timeout`; `check` also checks the wall clock when an in-process body returns (`bound_return=True`).

## Output

Step output never passes through a capture buffer: each child streams live through `steps.child.run` or a hidden `stream.run` marked `PROTOCOL` or `SECRET`, and `Reporter` writes its F1 lines under the same source label. Labels are `check:` or `test:` at command level, `check[<NN> <step name>]:` or `test[<NN> <step id>]:` for step lines and children, `test[preflight]:` for preflight probes, and `check[prepare]:` for prepare probes. A level stays inside the label (`check[02 PowerShell lint]: error: ...`), child text follows the label verbatim, blank lines are `label:`, and a trailing partial line flushes as `label: <partial>` at EOF. `test`'s `--quiet` suppresses only its progress lines and passing verdict; it never suppresses child output, skips, errors, warnings, the F4 table, totals, or failure lines. `Reporter` also writes the unchanged F4 table with green check, red cross, yellow en dash, and dim numbers, whose failure line names steps as `NN name` or `NN id`.

Color lives in `nucleus.core.output` (`Style`, `Palette`, `palette()`): `NO_COLOR` disables both streams, `CLICOLOR_FORCE` or a non-zero `FORCE_COLOR` enables both, and otherwise a stream colours only on a terminal with a non-dumb `TERM`. Raw ANSI escapes, `tput`, and `echo -e` are banned outside shared helpers (step 12, `src/nucleus_check/checks/repo_policy_pattern.py`); child output streams through the same palette.

## Schema step 07

Check step 07 (`src/nucleus_check/checks/schema_validation.py`) pairs each JSON and YAML data file with its inline `$schema` and validates it through `check-jsonschema`; a nucleus-owned data file needs an inline `$schema` pointing at a co-located schema, a missing or empty `$schema` is a per-file error, and an `http(s)` `$schema` is never fetched. Workflows and the dependabot configuration validate against builtin schemas. The exemption list `_EXEMPT` is the source of truth for the A8 exceptions in `.agents/skills/nucleus-policy/references/allow-and-deny-lists.md`.

Details: `.agents/instructions/step-runner.instructions.md`.
