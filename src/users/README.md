# User configuration

Per-user settings for home directories and the user registry. `default/` is the shared template; each real user has a sibling directory with overrides.

Registry domains, homedir overlay rules, placement taxonomy, and loader entry points: `.agents/instructions/user-config-placement.instructions.md` and `app-config-policy.instructions.md`.

## Jellyfin union at sync time

`jellyfin.json` follows the same per-user deep merge as other registry domains: each real user's effective payload is `default/jellyfin.json` merged with `src/users/<username>/jellyfin.json` via `lib.recursiveUpdate`, where array fields are replaced wholesale by design (the intended override contract, see `.agents/instructions/user-config-placement.instructions.md` and the `src/nucleus/users/registry.nix` docstring). The default file is empty (`accounts: []`, `libraries: []`) but still participates in that merge.

Jellyfin sync on the host is different: `src/nucleus_apply/jellyfin.py` (POSIX) and `src/nucleus_windows/apply.py` union every user's merged `accounts` and `libraries` into one shared Jellyfin instance (dedup by account id and library name at sync time). Both hosts use the same API client, in `src/nucleus_apply/jellyfin_accounts.py` and `src/nucleus_apply/jellyfin_libraries.py`.
