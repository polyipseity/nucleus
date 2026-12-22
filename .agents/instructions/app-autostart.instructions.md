---
description: "Use when adding, editing, or reviewing GUI/user app auto-start or menu-bar/tray-icon entries in apps.json or the convergence tooling (src/nucleus_integrations/autostart.py, src/nucleus_integrations/menu_bar.py, src/nucleus_windows/user_state.py). Enforces the never-app-owned-startup policy, platform-prefixed kinds, single uniform mechanism per platform, and the menu-bar icon registry."
name: "App Auto-Start & Menu-Bar Registry"
applyTo: "src/nucleus_integrations/apps.json, src/nucleus_integrations/apps.schema.json, src/nucleus_integrations/autostart.py, src/nucleus_integrations/menu_bar.py, src/nucleus_macos/app_autostart.py, src/nucleus_macos/menu_bar.py, src/nucleus_nixos/app_autostart.py, src/nucleus_nixos/menu_bar.py, src/nucleus_windows/user_state.py"
---

# App auto-start registry

One mechanism per app per host, ours rather than the app's: disable native auto-start, install a nucleus-owned mechanism (LaunchAgent, XDG `.desktop`, Run key or Startup `.lnk`), and neutralize app-owned agents in both plist forms. Embedded LoginItems cannot be unregistered on macOS 13+, so disable them in app settings and mark the app not fully convergent. `services.json` is for daemons; `apps.json` for foreground GUI, including menu-bar apps.

Registry kinds: `macos-launchagent`, `macos-system-extension`, `manual`, `nixos-xdg-desktop`, `windows-run-key`, `windows-startup-folder`. Platform-owned kinds carry platform prefixes; `autostartEnabled` is required for launched kinds and absent for `manual`. Converge through `nucleus_integrations.autostart` on every host; a new app must pass `verify`.

`statusIcon` in `apps.json` is the single source for menu-bar icons, converged by `nucleus_integrations.menu_bar`. MacBook hides icons by default except Amphetamine, Stats, Mounty, and OrbStack; system items have their own defaults and spacing uses 0 with fallback 4. ByHost plists go through `nucleus_integrations.menu_bar`, which resolves the console user before running `defaults`.

Full tables and commands: `.agents/skills/nucleus-platform/references/app-autostart.md`.
