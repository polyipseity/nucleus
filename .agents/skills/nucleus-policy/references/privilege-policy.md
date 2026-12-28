---
description: "Use when implementing, reviewing, or operating privilege prompts, strict mode, sudo sessions, root and Administrator refusals, or Windows elevation in nucleus entry points."
name: "Privilege Policy"
applyTo: "scripts/**, src/nucleus/**, src/nucleus_*/**"
---

# Privilege policy

`src/nucleus/core/sudo.py` is the single privilege-prompt policy for nucleus. `src/nucleus_windows/privilege.py` owns the Windows Administrator and console probes. A privilege is requested only when an operation cannot succeed without it. A required privilege fails clearly instead of warning or skipping; only non-escalatable checks remain best-effort: macOS Full Disk Access, `nucleus apply health-check`, and WHPX detection.

## Interaction and strict mode

Interactive prompting requires a controlling terminal and no strict marker. On POSIX, `sudo.controlling_terminal_available()` opens `/dev/tty` and checks that it is a terminal, so redirected stdin and stderr do not decide the policy. On Windows, `privilege.has_console_window()` requires an attached console window. `sudo.is_interactive()` is `not sudo.noninteractive_requested() and controlling_terminal_available()`; Windows has the equivalent console check.

`sudo.NONINTERACTIVE_ENV` is `NUCLEUS_NONINTERACTIVE`, and strict mode is requested only by the exact value `"1"`. The global flag is `nucleus --non-interactive` and must appear before the command token; a duplicate flag or a misplaced flag is rejected as a usage error. The root dispatcher sets `NUCLEUS_NONINTERACTIVE=1` for the duration of the invocation and restores the prior environment in `finally`. The checkout launchers `scripts/apply.py`, `scripts/bootstrap.sh`, `scripts/bootstrap.ps1`, and the bootstrap help inventory accept the same leading flag, reject any remaining occurrence as `unknown option '--non-interactive'`, list the two-space-indented launcher help line `--non-interactive  Forbid privilege prompts (equivalent to NUCLEUS_NONINTERACTIVE=1).`, and export the marker for the child process without mutating the launcher on help.

Strict mode and the absence of a controlling terminal both forbid a prompt. Internal, background, activation, scheduled, and nested callers always run with the marker set. They must verify a cached ticket or fail clearly; a missing ticket produces `noninteractive mode requires a cached sudo ticket`. Nested callers receive the marker through `sudo.with_noninteractive_env(...)` or an explicit environment entry and never inherit an allowed prompt. Scheduled and activation units for services and GC set `NUCLEUS_NONINTERACTIVE=1` in their environment. `nucleus svc health` forwards the marker through `_FORWARDED_ENV`, `nucleus gc` uses strict child environments, and `nucleus gc logs` and GC user re-entry pass the marker alongside the central prefix.

Classify `NUCLEUS_NONINTERACTIVE` as invocation-scoped. It is never provisioned in `src/nucleus/config/env-secrets.nix`, Windows Machine or User DSC environment catalogs, or a persistent all-process environment. A parent process sets it for one child invocation or one handoff and restores or scopes it there.

## Sudo session and prefix

One process owns at most one `sudo.SudoSession` for its privileged work. Interactive start offers one live `sudo -v` with inherited stdio and label `sudo`. Strict start, and every later check, runs the hidden `sudo -n -v` verification. A daemon refresher thread renews the ticket every `_REFRESH_SECONDS` (55 seconds) with hidden `sudo -n -v`; stopping joins the thread for at most 5 seconds. `SudoAuthError` retains the failed argv, status, and stderr and adds the cached-ticket reason only in strict mode.

`sudo.SUDO_PREFIX` is `("sudo", "-n")`. Every privileged child prepends the session's `prefix` or `sudo.SUDO_PREFIX`; no module defines a local sudo prefix tuple, a hidden `--sudo-prefix` option, or a `NUCLEUS_PRIVILEGE_COMMAND` override. This rule covers literal `("sudo", "-n")`, `sudo n`, and user-configurable command overrides; use `SudoSession.prefix` or `sudo.SUDO_PREFIX` instead. On NixOS only, `src/nucleus_utils/pwsh.nix` prepends `/run/wrappers/bin` to activation `PATH` with the strict marker because the setuid sudo wrapper lives there; macOS leaves `PATH` untouched.

The approved exception surfaces are fixed root-privilege drops and Windows Administrator probes, not escalation prompts: `src/nucleus_macos/_support.py`, `src/nucleus_macos/charge_limit.py`, and `src/nucleus_macos/host/services/default.nix` use `/usr/bin/sudo` only when root activation drops to the console user; `src/nucleus_windows/hermes_config.py` keeps its combined PowerShell Developer Mode and Administrator snippet because splitting changes its behavior. Do not add prompt spellings beside them.

## Command coverage

- `nucleus apply` starts one `SudoSession` through one helper and threads its prefix into Darwin, Linux home-manager, store audit, and post-rebuild privileged phases. Standalone `nucleus apply health-check` owns one session for store audit and stops it in `finally`. `nucleus apply` and standalone health-check refuse a POSIX root caller with `this command must not be run as root. Run as a regular user (sudo is used internally when needed).`
- `nucleus bootstrap` starts one POSIX session lazily before its first privileged step and stops it in `finally`. It refuses root on POSIX and Administrator on Windows with `this script must not be run as Administrator. Run as a regular user (elevation is managed internally when needed).` `--force-admin` bypasses only this elevated-caller refusal. The Nix installer preflight starts or verifies the shared session's ticket before downloading or running the pinned installer, because the installer's internal sudo needs that ticket; a strict call without one fails before download. macOS `/etc/synthetic.conf` append and PowerShell module provisioning use the same session and strict activation environment.
- `nucleus svc` starts one session when a selected action or system row needs system-scope privilege, and skips it for user-only selection, an already elevated caller, or missing sudo. The session prefix goes to privileged re-entry, while elevated re-entry runs the operation directly as root or Administrator. `nucleus svc health` marks the strict environment and forwards `NUCLEUS_NONINTERACTIVE` through re-entry. `nucleus svc reset-health --system` uses the central elevated re-entry helper.
- `nucleus gc` starts one session for non-root escalation unless the action is dry-run, unprivileged, on Windows, or already root. GC child commands and `run_as_user` re-entry use `sudo.SUDO_PREFIX` with `NUCLEUS_NONINTERACTIVE=1`. An unwritable SYSTEM log directory without a session is a concrete `GcError`. Root GC runs system steps directly without a session.
- `nucleus logs` has no privilege-prompt path and surfaces an unwritable managed root as an error. `nucleus update` has no local privilege flag or prompt; its normal global `--non-interactive` handling comes from the root dispatcher. Internal write, activation, health, cloud setup, and rebuild paths that spawn children mark their environments strict with `sudo.with_noninteractive_env(...)` or an explicit marker. A required operation without a cached ticket fails instead of skipping.

## Windows matrix

| Condition | `nucleus apply` behavior |
| --- | --- |
| `--params-json` without Administrator | Fail with the entry error before convergence; never relaunch. |
| `--params-json` with Administrator | Converge directly with `NUCLEUS_NONINTERACTIVE=1`; use the parameter document and clean it up. |
| Normal caller already Administrator | Refuse with the entry error; a regular user runs apply. |
| Normal non-Administrator, interactive console, no strict marker | Write the temporary parameter document and relaunch once through UAC; remove the document on both cancellation and completion. |
| Normal non-Administrator, strict marker or no console window | Fail clearly with the elevation-unavailable error before any UAC launch. |

Windows `nucleus bootstrap` refuses Administrator sessions unless `--force-admin`. GnuPG installs from the pinned installer's unpacked payload, verifies the installer hash, copies `bin` and `share` into the GnuPG directory, writes its portable marker, and extends the machine `Path`. An elevated `--force-admin` caller runs the payload step directly with encoded PowerShell. A non-Administrator caller needs `privilege.is_interactive()` and otherwise fails with `GnuPG installation needs an interactive console to escalate to Administrator; run it interactively, or use --force-admin from an elevated Administrator session` before the `Start-Process -Verb RunAs` launch. The direct path avoids the silent NSIS installer, which cannot skip sections. WinGet and uv tool convergence keep their existing noninteractive installer flags and do not use UAC.
