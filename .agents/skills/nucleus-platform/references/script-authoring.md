---
description: "Use when editing script-authoring rules for repo-root propagation, runtime toggles, health-check secret env, or machine age-key registration."
name: "Script Authoring Details"
applyTo: "scripts/**, src/nucleus_utils/**, src/**/*.ps1, src/nucleus_windows/platform/**"
---

# Script authoring details

`nucleus utils shell repo-root <script-dir>` checks `NUCLEUS_REPO_ROOT`, the SYSTEM `repo-root` file (`/Library/Application Support/nucleus/repo-root`, `/var/lib/nucleus/repo-root`), a walk up from that directory, then `git rev-parse`; `/nix/store/` values are rejected. `nucleus_apply.rebuild.install_repo_root` records the live checkout before the rebuild and again after it, because activation scripts run under `env -i`; `src/nucleus/posix/security.nix` preserves the env through `sudo`. A `--repo-root` flag may override but is never the only mechanism.

Runtime toggles live in `~/.local/state/nucleus/config.json`, default `true` when absent unless documented; `nucleus config` enforces them while services read directly for early boot. New keys need a shipped default in `nucleus_config.defaults.TEXT` (`src/nucleus_config/defaults.py`) and a matching fallback in every direct reader that bypasses `nucleus_config`. `applyHistoryLimit` defaults `256`; `0` disables writes, negative is unlimited. Use `admin` and `guest` in examples.

Privilege prompts, strict mode, cached-ticket failures, root and Administrator refusals, Windows UAC, and `--force-admin`: `.agents/skills/nucleus-policy/references/privilege-policy.md`.

`health-check` exports `SOPS_AGE_KEY_FILE` before its `sops -d` loop using `nucleus_apply.env.machine_age_key_path`, never a literal path (`sops.age.keyFile` in `src/nucleus/config/secrets.nix`, `_check_secret_health()`). `nucleus apply` calls `nucleus_apply.preflight.install_host_keys`, which creates `/etc/ssh/ssh_host_ed25519_key`, then `nucleus.core.sops.register_machine_age_key`, which derives with `ssh-to-age -i`, inserts before the `# -- machine keys end; personal SSH backup key below --` marker (indented by four spaces in `.sops.yaml:8`; rumdl MD038/no-space-in-code forbids leading spaces in inline code spans) when new, rewraps SOPS, and prints `git add`/`git commit`. It needs a GPG keyring and `ssh-to-age`; Windows registers the same key through `src/nucleus_windows/secrets/host_age_key.py`. `nucleus utils secrets materialize` flushes the SSH agent on fingerprint drift, with no empty-value guard, which would skip first provision.
