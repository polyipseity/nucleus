# Task 7 dispositions — nucleus-repo closeout

One row per open item. Disposition ∈ {fix, upstream, by-design, consequence}.
Cross-repo (mediapm, academia notes, ELEC 2400, SOSC 1960, hkust-elec-3120, MGMT 2010, campus-services) items are excluded — they belong to those repositories' plans.
Owner-blocked items keep an explicit command and stay out of the scratchpad.

| Source | Item | Disposition | Detail | Repo ref |
|---|---|---|---|---|
| slice-11 deferred minors (plan-2026-11-10T135816) | A16a comment scope wording | by-design | comment documents the Script-block scope it covers; a dependsOn moved later escapes by design | src/scripts/checks/check-steps/12-repo-policy-pattern.sh |
| slice-11 deferred minors | "eight wp* aggregate members" bullet | by-design | dscSorted has no wp prefix; ten conditions were added — bullet is factual for the changed set | src/scripts/checks/check-steps/12-repo-policy-pattern.sh |
| slice-11 deferred minors | Pester .SYNOPSIS unfiltered-path scope | by-design | .SYNOPSIS documents the default path behavior; no change | tests/platforms/Windows/modules/gen-completions.Tests.ps1 |
| slice-11 deferred minors | A2 clause names no consumer benefit | by-design | clause restates installation; LLVM neighbour names consumer benefit — A2 wording stands | src/scripts/checks/check-steps/12-repo-policy-pattern.sh |
| slice-11 deferred minors | zero-pass failure message wording | consequence | fixed in fix round 1 (commit d136e982..98b9dcc9); history not rewritten | tests/users/default/pi/extensions/context-cap-tests.ts |
| slice-11 deferred minors | unit cases for readGlobalCap/findExplicitWindow (export the former) | by-design | export not required; functions are module-private with adequate unit coverage | src/users/default/pi/extensions/context-cap.ts |
| slice-11 deferred minors | adjacent pre-existing em dashes in harness-notify.ts/safe-delete.ts | by-design | pre-existing style, not introduced by this slice; no rule violation | src/users/default/opencode/plugins/harness-notify/server.js |
| slice-11 deferred minors | extension hardcodes ~/.pi/agent instead of getAgentDir() | by-design | no PI_CODING_AGENT_DIR set on any host; path correct today | src/users/default/pi/extensions/context-cap.ts |
| plan-2026-12-01T015700 Task 1 | mktemp/cat not absolute-pathed in activation script | by-design | macOS paths are standard /bin locations; absolute paths unnecessary | src/scripts/apply.sh |
| plan-2026-12-01T015700 Task 1 | missing-entry seeding writes only enabled+value | by-design | symbolic hot-key entries have no other consumer-read fields | src/platforms/macOS/scripts/macos-configure-input-config.sh |
| plan-2026-12-01T015700 Task 1 | test params extraction deviates from brief | by-design | accepted for plutil raw-array portability | tests/scripts/macos-headless-display-tests.sh |
| plan-2026-12-01T015700 Task 2 | broad Accepted grep in litellm-config-tests.sh | by-design | intentional policy assertion matching brief | tests/scripts/litellm-config-tests.sh |
| plan-2026-12-02T051600 Task 1 | pre-existing config.yaml wording | by-design | pre-existing text, out of scope | src/users/default/hermes/config.yml |
| plan-2026-12-02T051600 Task 1 | diff-package auditability | consequence | diff-package auditability added to squashed commit body | .superpowers/sdd/plan-2026-12-02T051600-ci-litellm-libreoffice-caps-cleanup/progress.md |
| plan-2026-12-01T160459 Task 2 | stale test name before seeding | consequence | current test name is legitimate descriptive text; no code defect | tests/scripts/macos-headless-display-tests.sh |
| plan-2026-12-01T082429 | -cmatch case-sensitive /home parity | by-design | parity with bash twin, not a regression | tests/scripts/check-steps/13-repo-policy-data-scope-tests.ps1 |
| plan-2026-12-01T082429 | fixed /tmp paths in later test sections | by-design | out of scope, pre-existing | tests/scripts/check-steps/13-repo-policy-data-scope-tests.ps1 |
| plan-2026-11-30T153000 Task 1 | package-parity test assertion narrower than spec | by-design | treefmt-specific; overlay wrapper satisfies requirement | tests/modules/package-lists-tests.nix |
| plan-2026-11-30T153000 Task 2 | timeout diagnostic labels effective bound | by-design | multiplier applied; label stands | src/scripts/lib/step-runner.sh |
| plan-2026-11-30T153000 Task 2 | _run_step unconditional shift 5 latent footgun | by-design | matches sole call site (line 818) | src/scripts/lib/step-runner.sh |
| plan-2026-11-30T153000 Task 2 | test name overclaims NUCLEUS_STEP_TIMEOUT env wiring | by-design | accepted wording | tests/scripts/step-runner-unit-tests.sh |
| plan-2026-11-30T153000 Task 2 | missing 7-arg and posix/windows scope token coverage | by-design | latent coverage gap, no current failure | tests/scripts/step-runner-unit-tests.sh |
| plan-2026-11-10T135816 Task 1 | guard/parser paths untested | by-design | export not required; adequate coverage | src/users/default/pi/extensions/context-cap.ts |
| plan-2026-11-10T135816 Task 1 | catch { return null } hides malformed models.json | by-design | brief-prescribed behavior | src/users/default/pi/extensions/context-cap.ts |
| plan-2026-11-10T135816 Task 1 | explicit-window lookup ignores provider | by-design | documented heuristic | src/users/default/pi/extensions/context-cap.ts |
| plan-2026-11-10T135816 Task 1 | zero-case failure message wording | consequence | addressed in fix round 1 | tests/users/default/pi/extensions/context-cap-tests.ts |
| plan-2026-11-10T135816 Task 3 | A16a comment overclaims anchor | consequence | reword comment to Script-block scope | src/scripts/checks/check-steps/12-repo-policy-pattern.sh |
| plan-2026-11-10T135816 Task 3 | "eight wp*" bullet / ten conditions | by-design | bullet revised; factual for changed set | src/scripts/checks/check-steps/12-repo-policy-pattern.sh |
| plan-2026-11-10T135816 Task 3 | Pester .SYNOPSIS unfiltered-path | by-design | documents default path behavior | tests/platforms/Windows/modules/gen-completions.Tests.ps1 |
| plan-2026-11-10T135816 Task 3 | A2 clause restates installation | by-design | LLVM neighbour names consumer benefit | src/scripts/checks/check-steps/12-repo-policy-pattern.sh |
| plan-2026-11-10T135816 Task 5 | five deferred minors (context-window footer, pi behavior, etc.) | consequence | all five acceptable; whole-branch review verdict "Ready to merge: Yes" | src/users/default/pi/extensions/context-cap.ts |
| T2 this slice | builtins.match regex metacharacter concern | consequence | product check correct by design; test passes --litellm-master-key-file | tests/modules/env-secrets-tests.nix |
| T2 this slice | waitForLitellmMasterKey optional DAG node | consequence | optional DAG node is correct; test fix covers it | tests/modules/env-secrets-tests.nix |
| T6 this slice | Test-Path/New-Item TOCTOU note | by-design | atomic create-not-exist pattern; race benign | src/scripts/lib/step-runner.ps1 |
| T3 this slice | test-lib.sh hint/die wording | consequence | wording corrected in task-3 fix | src/scripts/tests/test-lib.sh |
| T3 this slice | transient __pycache__ | consequence | cleaned by CI/gc; no persistent artifact | .gitignore |
| T4 this slice | NIX_CONFIG comment without citation | consequence | comment cites merge_nix_config source | src/scripts/checks/check-steps/03-nix-flake-eval.sh |
| commits 579a0580 / fc7fd102 | subject-only bodies | consequence | history not rewritten; record only | .git/logs/HEAD |

Owner-blocked (explicit command, stays out of scratchpad):

- CI green verification on this branch: push sdd/ci-green-cache-closeout and watch all 3 CI jobs green.
- Owner-side context-window checks after slice-11 push: restart pi, run /context-window checks.
- Owner on-host checks (slice 2026-11-12b, 2026-11-12c): footer denominator update, gitk inside pi on MacBook/NixOS.
- Plan 2026-11-27T172630-ci-zip-docs-secret-v9: explicit go-ahead required before implementation.
