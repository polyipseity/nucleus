---
name: pssa-rule-benchmark
description: "Benchmark each PSScriptAnalyzer rule independently to identify slow rules and measure per-rule performance. Use when debugging slow lint runs, optimizing the `check pwsh` PSSA path (src/nucleus/core/pssa.py), or profiling PSSA rule timing."
argument-hint: "[--runs N] [--seed N] [--rules A,B] [--skip-existing]"
---

# PSScriptAnalyzer per-rule benchmarking

## When to use

- Debug why the `check pwsh` PSSA path (src/nucleus/core/pssa.py) or `Invoke-ScriptAnalyzer` is slow
- Profile individual rule timing across the repository's `.ps1` files
- Compare performance between PSScriptAnalyzer versions
- Identify rules that dominate total lint time

## Prerequisites

- `pwsh` 7+, `PSScriptAnalyzer`, and `git` on `PATH`
- Run from the repository root: the tool lists files with `git ls-files` and resolves the shared PowerShell guard at `src/scripts/lib/pwsh-guard.ps1` from there
- Run through the repository environment, which carries the `nucleus` package the tool imports: `uv run --locked python ...`
- Settings file `PSScriptAnalyzerSettings.psd1` is bundled in the skill folder; tweak `Severity` / `ExcludeRules` there

## Procedure

Run the benchmark:

```bash
uv run --locked python .agents/skills/pssa-rule-benchmark/main.py
```

Optionally tune runs, rule scope, or output path:

```bash
# 5 runs per rule (default: 3)
uv run --locked python .agents/skills/pssa-rule-benchmark/main.py --runs 5

# Write results elsewhere
uv run --locked python .agents/skills/pssa-rule-benchmark/main.py --results-file /tmp/my-results.json

# Benchmark two rules only
uv run --locked python .agents/skills/pssa-rule-benchmark/main.py --rules PSAvoidUsingCmdletAliases,PSShouldProcess

# Reproduce a shuffle order printed by an earlier run
uv run --locked python .agents/skills/pssa-rule-benchmark/main.py --seed 12345

# Skip existing rules (resume after partial run; skipped rules keep their rows)
uv run --locked python .agents/skills/pssa-rule-benchmark/main.py --skip-existing
```

`--runs 1` is supported: every summary row counts exactly the rows recorded for it, so a single run reports `Runs: 1` with mean, min, max, and median equal and a standard deviation of 0. `--skip-existing` merges: rules skipped because the file already records enough runs keep the rows already recorded there, so the written file still describes every rule it holds. On load, duplicate entries and entries for rules the settings no longer enable are dropped and reported. When every enabled rule is skipped, the run reports that and leaves the file untouched. A rule name `--rules` names that the settings do not enable is an error, not a skipped rule.

The benchmark launches a **separate `pwsh` subprocess per task**. This ensures complete isolation: no cross-rule state leaks, no cached AST or module state. Each subprocess imports `PSScriptAnalyzer` fresh and runs `Invoke-ScriptAnalyzer` against all tracked `.ps1` files using the given rule in isolation (via `IncludeRules` + empty `Rules` hashtable). Subprocess output (JSON) is parsed by the driver.

The task execution order is **globally randomized** using a printed seed (for reproducibility). Each task outputs progress: `[N/222 (P%)] RuleName (run R/R)` with elapsed time and diagnostic count. Results are checkpoint-incremented every 10 tasks to `<ResultsFile>.raw`, so partial output survives interruption.

### A run that does not measure

A task that times out (`--timeout`, default 600 s), exits non-zero, or prints something outside the engine's JSON contract is an **unmeasured run**. It contributes no duration and it is never dropped: the rule still gets an entry, carrying `Runs: 0`, null timing fields, and one `Failures` element per failed run. Timed-out and failed rules are listed under an `unmeasured rules` heading on stderr. A rule that partly measured counts only its measured rows and lists the rest under `Failures`, so a slow rule can never hide behind a failed run.

## Known performance (recorded run: macOS Apple Silicon, pwsh 7.6.3, PSScriptAnalyzer 1.25.0, 128 files × 63 rules × 3 runs; reproduction 2026-11-04 on pwsh 7.6.6 counted 240 files; 2026-11-06 settings enable 74 rules, 222 tasks at --runs 3). This table records the PowerShell implementation and predates the Python port; the ported tool times the same analyzer call, so the ranking still holds

| Metric | Mean | Max | StdDev | Notes |
| ------------------------------ | ----- | ----- | ------ | -------------------------------------- |
| **Total wall-clock** | — | ~681s | — | 189 tasks randomized (recorded run) |
| `PSAvoidUsingCmdletAliases` | 67.2s | 98.3s | 22.6s | High variance: `Get-Command` per file |
| `PSUseCmdletCorrectly` | 43.3s | 62.4s | 13.9s | `Get-Command` per file |
| `PSShouldProcess` | 42.8s | 54.0s | 8.4s | `Get-Command` per file |
| `PSUseConstrainedLanguageMode` | 1.1s | 2.9s | 1.2s | Spikes on constrained-mode checks |
| All other 59 rules | <1.2s | <1.4s | — | Bulk completes in ~190s |

The three slow rules (`PSAvoidUsingCmdletAliases`, `PSUseCmdletCorrectly`, `PSShouldProcess`) together consume ~77% of total benchmark time. Their slowness is a PSScriptAnalyzer engine limitation (each queries `Get-Command` per file), not the rule definitions themselves. `PSAvoidUsingCmdletAliases` shows high run-to-run variance (45–98s), suggesting sensitivity to system load / AMT JIT warmup.

## Interpreting results

`ElapsedMs` is wall-clock time of the analyzer call alone: the stopwatch starts after the module import and the settings parse, so every rule is timed on the same footing. The two `Get-Command`-intensive rules are a PSScriptAnalyzer engine limitation, not the rule definitions themselves.

## Internals

The tool is Python (`main.py` plus the `pssa_rule_benchmark/` package). **PSScriptAnalyzer has no Python equivalent**, so the boundary sits where the analyzer itself is needed: the engine (`pssa_rule_benchmark/engine.py`) is a PowerShell text the driver writes into a scratch directory, and it does exactly two things, `list` and `measure`. The repository's Python driver (`src/nucleus/core/pssa.py`) runs the settings-filtered rule set over the tracked tree with no single-rule or timing mode, so it is not this skill's caller.

- **The boundary cannot move further out**: `Invoke-ScriptAnalyzer` and `Get-ScriptAnalyzerRule` live in the PSScriptAnalyzer module and are executed by the PowerShell runtime; nothing outside `pwsh` can enumerate or run its rules.
- **The boundary cannot move further in**: one measurement needs a fresh process running one rule, which is what the engine's `measure` mode is. Anything smaller stops being a measurement.
- **Rule discovery**: the `list` call returns the PowerShell version, the analyzer version, the settings contents, and every rule the module ships. The driver applies the settings (`Severity` in, `ExcludeRules` out), sorts by name, and owns the task matrix.
- **Settings**: the bundled `PSScriptAnalyzerSettings.psd1` is read by the engine through `Import-PowerShellDataFile`, because a `.psd1` is PowerShell data, not JSON.
- **File discovery**: `git ls-files '*.ps1'` through `nucleus.core.tree`, version-controlled files only. A tracked path missing from the working tree is skipped with a warning.
- **Task matrix**: all enabled rules × `--runs` (default 3) = $N$ tasks, then shuffled with the printed seed.
- **Subprocess wall**: `nucleus.core.process` with a per-task deadline, stdout and stderr captured separately, and a process group the deadline can end. Exit 0 plus a JSON object is a measurement; anything else is an unmeasured run.
- **Aggregation**: per rule across the rows recorded for it: `Runs` (the measured row count), `MeanMs`, `MinMs`, `MaxMs`, `StdDevMs` (population stddev), `MedianMs`, `MeanDiagCount`, plus `FailedRuns` and `Failures`. Raw per-run data is always a `RawData` array, and the results file is always a JSON array, with sorted keys and two-space indent.
- **Resume**: with `--skip-existing`, rules that already have `--runs` rows are not re-run and their entries are carried into the written file unchanged; rules that are re-run replace their own entry, including when the re-run failed to measure.
- **Incremental output**: raw rows saved to `<ResultsFile>.raw` every 10 tasks; deleted on success. Final aggregated JSON written to `ResultsFile`.
- **Self-test**: the aggregation and merge self-test is a pytest suite, because the tool is Python and the repository runs its tests that way. `uv run --locked pytest .agents/skills/pssa-rule-benchmark/tests_benchmark` needs neither `git` nor PSScriptAnalyzer.

## File layout

```text
.agents/skills/pssa-rule-benchmark/
├── SKILL.md                               # This file
├── PSScriptAnalyzerSettings.psd1          # Rule severity/exclusion config
├── main.py                                # Entry point, run through uv
├── conftest.py                            # Anchors the package for the test suites
├── pssa_rule_benchmark/
│   ├── cli.py                             # Task matrix, progress, report
│   ├── engine.py                          # The pwsh boundary: list and measure
│   └── aggregate.py                       # Aggregation, resume merge, file shape
├── tests_benchmark/                       # pytest suites for the aggregation and the CLI
└── pssa-rule-benchmark-results.json       # Latest aggregated results (63 rules × 3 runs) (reference data)
```
