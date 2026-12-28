---
name: "Service Scope Ownership Reference"
description: "Reference: service scope ownership, per-scope state and log roots, reset owners, and the service-state audit. Read on demand when adding, changing, or auditing scoped service state or logs."
---

# Service scope ownership

A service row's host entry `scope` is the ownership boundary for its service state and logs. It selects the native root, the supervisor domain, the health store, the log root, and the activation hook that re-arms health records. The rule is one-directional: a scope writes only its own root, and an operation refuses a flag or store that contradicts the row's declared scope.

The authority is the host entry in `src/nucleus_svc/services.json`. `nucleus_svc.registry.scope_of` and `scope_of_document` resolve an exact row or prefix-match instance and raise on an unresolved row or an unknown scope, so callers never guess a default.

## Native roots

| Host | USER root | SYSTEM root |
| --- | --- | --- |
| MacBook | `~/Library/Application Support/nucleus` | `/Library/Application Support/nucleus` |
| NixOS | `~/.local/share/nucleus` | `/var/lib/nucleus` |
| Windows | `%LOCALAPPDATA%\nucleus` | `%ProgramData%\nucleus` |

Sources: `src/nucleus/core/roots.py` and `src/nucleus/config/nucleus-roots.nix`. `NUCLEUS_USER_ROOT` overrides the USER root for one process; the Windows SYSTEM watchdog task sets it to the primary user's root. The SYSTEM root has no per-process override.

## Ownership matrix

| Concern | USER scope | SYSTEM scope |
| --- | --- | --- |
| Authority | Host entry `scope: "user"` | Host entry `scope: "system"` |
| Health records | `<USER root>/state/service-stats/<safe instance>.json` | `<SYSTEM root>/state/service-stats/<safe instance>.json` |
| Native root resolver | `context.user_root()` honours `NUCLEUS_USER_ROOT` | `context.system_root()` has no override |
| Log root | `$logging.<host>.logDir` | `$logging.<host>.systemLogDir` |
| Supervisor domain | User launchd agent or systemd user unit, Windows user task or HKCU autostart | System launchd daemon or systemd system unit, Windows SCM service or system task |
| Reset owner | Home Manager activation (`--user`) | macOS or NixOS system activation (`--system`); Windows elevated deployment resets both scopes |

Health records live in one scope-bound `nucleus_svc.health_records.HealthStore`. `HealthStore.for_scope` binds `user` to `context.user_root()` and `system` to `context.system_root()`. The Windows watchdog's environment token makes its user-scope rows reach the primary user's USER root; system-scope rows still reach the SYSTEM root.

## Host writers

| Host | USER store writers | SYSTEM store writers |
| --- | --- | --- |
| MacBook | `local.service-watchdog-user` launchd user agent runs `watchdog --scope user`; `local.betterdisplay-heartbeat`, a user row, records success through its row store | `local.service-watchdog` launchd daemon runs `watchdog --scope system` with `HOME=/var/root` |
| NixOS | `nucleus-service-watchdog-user.service` systemd user unit runs `watchdog --scope user` | `nucleus-service-watchdog.service` systemd system unit runs `watchdog --scope system` |
| Windows | The single `\nucleus\service-watchdog` scheduled task runs as SYSTEM, carries `NUCLEUS_USER_ROOT` set to the primary-user root, and opens the row scope store for each user row | The same task opens the SYSTEM store for each system row; it passes no `--scope` filter |

Sources: `src/nucleus_macos/platform/launchd-agents.nix`, `src/nucleus_macos/host/service-watchdog.nix`, `src/nucleus_nixos/host/activation.nix`, `src/nucleus_windows/host/system/scheduler.dsc.yml`, and `src/nucleus_svc/watchdog.py`.

The Windows SYSTEM watchdog is the only elevated runtime process that writes the USER root. Elevated Windows deployment is the other elevated USER-root writer: it resets the USER store through `service-health --scope user` (see reset owners). The runtime write is deliberate and row-scoped: the task carries the primary-user root token so user rows resolve the primary USER store, and only a user-scope row opens that store. Every other system-scope watchdog writes the SYSTEM store only.

## Reset owners

| Host and scope | Owner | Command | Source |
| --- | --- | --- | --- |
| USER, all POSIX hosts | Home Manager `home.activation.resetServiceHealth`, ordered between `setupLaunchAgents` and `linkGeneration` | `nucleus svc reset-health --user` | `src/nucleus_svc/service-activation.nix` |
| SYSTEM, MacBook | nix-darwin `system.activationScripts.extraActivation` before the internal extra activation hook | `nucleus svc reset-health --system` | `src/nucleus_macos/host/activation.nix` |
| SYSTEM, NixOS | `system.activationScripts.nixosResetServiceHealth`, ordered after root symlinks | `nucleus svc reset-health --system` | `src/nucleus_nixos/host/activation.nix` |
| USER and SYSTEM, Windows | Elevated Windows deployment in `_services` | `service-health --scope user`, then `service-health --scope system` | `src/nucleus_windows/apply.py` and `src/nucleus_windows/service_entries.py` |

The Windows deployment resets both scopes explicitly. The user-scope call reaches `service_health_main` (`src/nucleus_windows/service_entries.py`), which calls `reset_scope("user")` and binds `HealthStore.for_scope("user")` to `context.user_root()`. That resolver reads `NUCLEUS_USER_ROOT` when set, otherwise the Windows default `%LOCALAPPDATA%\nucleus` (`src/nucleus/core/roots.py`). The deployment passes the same root into DSC: `_dsc` in `src/nucleus_windows/apply.py` supplies `--user-root managed_paths.user_root(os.environ)`, and `apply_configuration` in `src/nucleus/dsc/apply.py` substitutes its exported `USER_ROOT_TOKEN` (`__NUCLEUS_USER_ROOT__`) with that value; `src/nucleus_windows/host/system/scheduler.dsc.yml` places the token in the watchdog task's `$env:NUCLEUS_USER_ROOT` assignment. In one apply environment both resolve the same primary USER root.

## Elevated mutation boundary

`nucleus svc health clear`, `nucleus svc health set-blocked`, `nucleus svc unblock`, `nucleus svc start --unblock`, and `nucleus svc restart --unblock` on a SYSTEM row replay through one sudo session on POSIX (`health_cli.mutate`); USER rows never elevate. `nucleus svc reset-health --system` elevates through sudo when not already root, while `--user` runs directly. Host activation calls run as root with `--system` and Home Manager calls run as the user with `--user`.

`health_cli.scope_for` and the Windows `service_health_main` refuse `--user` or `--system` when it contradicts the registry row scope. A caller cannot redirect a record write to another scope's store by naming a different flag.

## Service state and log classification

| Path or state | Classification | Evidence |
| --- | --- | --- |
| Health records | Per-scope store under `<scope root>/state/service-stats`; folder-qualified Windows task ids are flattened with `safe_instance_name` | `src/nucleus_svc/health_records.py` |
| Service log capture | Per-scope log roots from `$logging`; POSIX and Windows host units capture system-scope output under `systemLogDir` and user-scope output under `logDir`; NixOS system units use journald where no file capture exists | `src/nucleus_macos/host/*.nix`, `src/nucleus_nixos/host/*.nix`, `src/nucleus_windows/host/system/scheduler*.dsc.yml`, `src/nucleus_windows/system_services.py` |
| Service enable gates | Carrier follows row scope; Windows elevated apply clears and repairs gates per row carrier without writing scoped state roots; HKCU autostart rows have no enable gate | `src/nucleus_windows/managed_services.py`, `src/nucleus_svc/actions.py` |
| Supervisor state | Probes, actions, and diagnostics use the row scope; the watchdog generation token lives in the row-scope health record | `src/nucleus_svc/watchdog.py`, `src/nucleus_svc/supervisor.py`, `src/nucleus_svc/actions.py`, `src/nucleus_windows/host_services.py` |
| BetterDisplay heartbeat | User scope on macOS; writes the user health record only | `src/nucleus_macos/heartbeat_betterdisplay.py`, `services.json` |
| Apply run logs and history | User-command state: `<USER root>/logs/apply-<stamp>.log` and `<USER root>/state/apply/history.jsonl` | `src/nucleus_apply/runlog.py`, `src/nucleus_apply/history.py` |
| CamillaDSP heartbeat state | User-scope app state under XDG state or `%LOCALAPPDATA%\nucleus\camilladsp`; not a service framework record | `src/nucleus_svc/camilladsp_heartbeat.py` |

macOS activation chowns the system log subdirectories of rows with `runAsUser: true` to the console user, so a system-scope daemon that launchd runs as that user can still write its capture logs under `systemLogDir` (`src/nucleus_macos/host/activation.nix` and `src/nucleus_apply/activation.py`).

## Audit evidence

The audit searches `state_dir`, `service-stats`, `user_root`, `system_root`, `log_dir`, and activation writers in `src/` and inspects every owner.

| Search | Owners inspected | Result |
| --- | --- | --- |
| `state_dir` | `src/nucleus_svc/health_records.py`, `src/nucleus_svc/camilladsp_heartbeat.py`, `users/default/hermes/plugins/harness-bridge/__init__.py` | Health store uses the scope root; CamillaDSP heartbeat uses user app state; harness bridge is user-command state outside service ownership |
| `service-stats` | `src/nucleus_svc/health_records.py`, tests, and `scripts_support.py` | One health library owns the path; no second writer |
| `user_root` and `system_root` | `src/nucleus_svc/health_records.py`, `src/nucleus_svc/context.py`, `src/nucleus_svc/daemons.py`, `src/nucleus_svc/watchdog.py`, `src/nucleus_apply/`, `src/nucleus_windows/apply.py`, non-service commands | Scope-bound health store; user-command and apply state use the USER root; elevated Windows deployment resets both scopes by design |
| `log_dir` and `system_log_dir` | `src/nucleus_svc/context.py`, `src/nucleus_svc/log_management.py`, `src/nucleus_svc/logview.py`, `src/nucleus_apply/env.py`, host unit definitions, Windows service definitions | Host capture follows `systemLogDir` for system-scope units and `logDir` for user-scope units; log viewing reads both declared roots read-only; apply run logs use the USER root |
| Activation writers | `src/nucleus_svc/service-activation.nix`, `src/nucleus_macos/host/activation.nix`, `src/nucleus_nixos/host/activation.nix`, `src/nucleus_windows/apply.py`, `src/nucleus_apply/activation.py`, `src/nucleus_logs/tree.py` | USER reset is Home Manager only; SYSTEM reset is system activation; Windows deployment resets both; log tree provisioning separates SYSTEM and USER roots |

## Audit findings

No service framework writer crosses to the other scope's root. The ownership model above is the durable policy for new state and log writers, and the health-records docstrings and schema descriptions state the same rule.

Declared elevated writer (owner ruling): the Windows SYSTEM watchdog writes the primary user's USER store for user-scope rows through the task's `NUCLEUS_USER_ROOT` token. Each row resolves its own scope store, and system rows never open the USER store. This is the declared Windows host writer, not a violation.

Adjacent deviations awaiting owner ruling:

- `src/nucleus_svc/daemons.py` runs `caddy` with state under `<USER root>/caddy`. On macOS the system-scope `caddy` launchd daemon runs as the console user (`runAsUser: true` in `services.json`), so the process is user-context application state rather than a system-context write into the USER root. Windows Caddy keeps its state under `%ProgramData%\nucleus\caddy` in `src/nucleus_windows/caddy_service.py`, and NixOS uses `services.caddy`.
- `src/nucleus_svc/daemons.py` `camilladsp_run` defaults its `-o` log to `context.log_dir()/camilladsp/camilladsp.log` and its state file to `~/.local/state/camilladsp/statefile.yml`. The POSIX units run as the primary user (`UserName` or `User` set to the primary username), so this is user-context app state and log output; macOS launchd capture still uses `systemLogDir`, and NixOS uses journald.
- `src/nucleus_svc/camilladsp_heartbeat.py` on Windows keeps state under `%LOCALAPPDATA%\nucleus\camilladsp`, inside the USER root but outside `<USER root>/state`; the row is user scope on every host.
