# MacBook manual steps

Steps `nucleus apply` cannot do. Everything else is already converged.

## system

1. `/nix` missing before the first Nix install: run `scripts/bootstrap.sh` (it hands over to `nucleus bootstrap`), reboot when prompted, then re-run bootstrap. Apply never edits `/etc/synthetic.conf`.
2. Cloud mounts need no file system extension: rclone loads fuse-t and mounts through a local NFSv4 server, so a fresh install has nothing to enable or approve. If a fuse-t enablement prompt ever appears, it targets the optional FSKit mode the mounts do not use; leave it off.
3. Never install a kernel extension for the mounts.
4. NTFS read-write: ntfs-3g needs the declared `fuse-t` cask. An absent provider means that cask is missing: install it (`brew install --cask fuse-t`) and re-run apply, then launch Mounty and remount from the menu-bar icon. Read-only after Windows Fast Startup: unmount, `sudo ntfsfix /dev/diskXsY`, reconnect. A failed ntfs-3g build logs to `/Library/Application Support/nucleus/logs/ntfs-3g-build.log`.
5. Mounty's embedded `com.cu4uc.MountyHelper` cannot be unregistered by a script on macOS 13+: turn it off in Mounty's settings so only the registry-driven launch agent remains.
6. Hide MiddleClick from the menu bar with command-drag until the icon shows the ✖️ mark. The icon returns each time the app relaunches. Parsec has no hide option, so hide it per session the same way.
7. Grant Accessibility to BetterDisplay, Chrome Remote Desktop Host, and MiddleClick, and Screen Recording to BetterDisplay and Chrome Remote Desktop Host.
8. Grant Automation to the terminal that runs `nucleus vm setup`, so UTM imports can be approved.
9. Allow full disk access for remote users: System Settings > General > Sharing > Remote Login > (i) > Allow full disk access for remote users.
10. LuLu's icon is hidden through `noIconMode`, so reopening LuLu restores its preferences window.
11. The nix daemon's priority cannot be tuned from `nix.custom.conf`: `daemon-nice-level` and `daemon-ionice-level` are NixOS systemd options rather than settings this nix reads. A wrong name there fails the check pipeline.
12. pi reports its sandbox state through the `sandbox` status indicator: `SANDBOX: srt` inside the srt sandbox and `SANDBOX: NONE (unsandboxed)` outside it. Run `/sandbox-status` for the evidence, mode, resolved `rm`, `safe-rm`/`rip` presence, and the `safe-delete` filter's `unproven` setting. The unsandboxed warning is emitted once per process.
13. Caps Lock uses `NSGlobalDomain.TISRomanSwitchState = 0`, written by defaults and hot-applied by `nucleus apply internal macos configure_caps_lock` during activation via the private HIToolbox `TISSetRomanSwitchState` path. `TISSetRomanSwitchState` is process-local and TextInput agent restart is SIP-blocked, so an app that cached the old state may still need relaunch or next login. `hidutil property --set '{"CapsLockDelayOverride":0}'` controls the separate long-press delay (`kCapsLockDelayMS 75` in `IOHIDKeyboardFilter.mm`). It is not the same knob as this switch.

## macOS settings with no API

1. Charge limit: set System Settings > Battery > (i) > Charge Limit to 80 % once. Apply converges the firmware gate with `battery maintain 80`; the native limit is the backstop when that helper breaks. Confirm the firmware gate with `sudo /usr/local/co.palokaj.battery/smc -k CHWA -r` (`01` = engaged) and the result with `pmset -g batt` (`80%; AC attached; not charging`).
2. Finder sidebar favorites: log out and back in when apply reported a sidebar failure.

## apps

1. Sign in to the App Store so `mas` can provision Amphetamine.
2. Install Amphetamine Power Protect per its upstream README: copy the script to `~/Library/Application Scripts/com.if.Amphetamine/` and the sudoers file to `/private/etc/sudoers.d/`, then re-run `nucleus apply`. The install toggle itself is declarative (`Enable Power Protect Install`).
3. Picard: sign in and add the AcoustID API key under Options.
4. Equaliser: open it once, then approve its audio driver in System Settings > Privacy & Security > Extensions > Audio Extensions. It is menu-bar-only: never add a LaunchAgent.
5. CamillaDSP: run `camilladsp --version`, then approve BlackHole in System Settings > Privacy & Security and grant Microphone.
   - After an apply, confirm device detection from the daemon's own log: `~/Library/Application Support/nucleus/logs/camilladsp-heartbeat/stderr.log` carries a `device_selection` record on the first tick the loop resolves and again whenever the decision changes, naming `config`, `capture`, `default_output`, `target_available`, and `target`.
6. OBS virtual camera: start the virtual camera once, then approve the Driver Extension under Privacy & Security and grant Camera. OBS 28+ installs the CoreMediaIO plugin on first launch, so nothing needs installing by hand.
7. Stats ships `eu.exelban.Stats.LaunchAtLogin`. If two Stats processes start at login, open Stats > Open application settings and turn Start at login off. Do not run `sfltool resetbtm`, which clears login items for every app.
8. OrbStack's menu bar applet is toggled declaratively through the macOS 26 Control Center gate. To restore it after a manual toggle: System Settings > Menu Bar > OrbStack > Allow in the Menu Bar.
9. Raycast: if you set the clipboard shortcut to `⌥ ⌘ C`, clear it in Raycast settings.
10. `XQuartz` supplies the X11 server the sandbox allowlist expects. Launch it once after apply so `/private/tmp/.X11-unix/X0` exists, and approve its first-launch prompts; an X11 client started from pi then reaches it inside srt. A second display needs its own `network.allowUnixSockets` entry.

## secrets and remotes

1. Generate `rclone_config_pass`: `openssl rand -hex 64` into `rclone_config_pass` in `src/secrets/users/<username>.yml`, commit, re-run `nucleus apply`. Delete `~/.config/rclone/rclone.conf` first when unencrypted remotes exist.
2. Run `nucleus cloud setup` and complete `rclone config` for GoogleDrive, iCloud, and OneDrive.
3. Cloud mounts supervise themselves; no manual step is needed. `nucleus cloud status` prints each mount's state with the last 20 lines of its retained mount log under the host's log root; `nucleus cloud restart` stops the mounts and lets the platform manager bring them back.

## recovery

1. Caddy local-CA trust runs during apply. To redo it: `sudo caddy trust --address 127.0.0.1:2019`.
2. Lock-screen wallpaper: apply rewrites the WallpaperKit store and warns when macOS denies the write. To fix it by hand, choose Photos in System Settings > Wallpaper > Screen Saver, point it at `~/Pictures/wallpapers`, then lock the screen to confirm.
3. Pre-login (FileVault) wallpaper: if the image is stale, set the wallpaper in System Settings and log out to let macOS export it. Some machines never export (missing space map in WallpaperAgent); then the image stays as-is.
4. LiteLLM returning HTTP 429/500 (`Missing credentials`, `No deployments available`) on every `default` request means the daemon was built with no `KEYFILE:ENVVAR` pairs, usually because `src/nucleus/config/env-secrets.nix` is out of sync with the decrypted SOPS secrets. Check `sudo launchctl print system/local.litellm | grep ProgramArguments`, then run `nucleus apply` and `nucleus svc restart litellm`. `ai.nix` fails eval first when the catalog declares keys that resolve to nothing.
5. Activation runs the Python tools from the sealed store path built in `src/nucleus/config/python-env.nix`, so a broken user environment cannot break activation. A failing build leaves the active generation untouched, so recovery is a plain rebuild or rollback with no Python setup.
6. Apply requires 16 GB free on the filesystem holding the Nix store; `--min-free-bytes 0` disables only that disk-space check while connectivity, secrets, log, and store checks still run.
7. Jellyfin admin sign-in failing: stop the server with `nucleus svc stop jellyfin --disable`, set `<IsStartupWizardCompleted>true</IsStartupWizardCompleted>` to `false` in `/Users/Shared/Jellyfin/config/system.xml`, start it with `nucleus svc start jellyfin --enable`, then finish the setup wizard at `http://127.0.0.1:8096`, which creates an administrator and marks the flag complete again. An unmarked wizard stays open to the network, which the migration page calls a security risk (<https://jellyfin.org/docs/general/administration/migrate>), and the wizard is documented at <https://jellyfin.org/docs/general/post-install/setup-wizard>. Seal the password of the account that now signs in into `jellyfin_password` in `src/secrets/users/<username>.yml` and re-run `nucleus apply`. The account declared in `src/users/<username>/jellyfin.json` is the second candidate: when it still exists and only its password drifted, reset it while signed in as the administrator and seal that value instead, because apply reports the same sign-in failure until the two agree.

## speech to text

1. Transcribe a file: `whisper-cli -m "$HOME/Library/Application Support/nucleus/models/ggml-base.en.bin" -f <audio-file>`.
2. Transcribe live: `whisper-stream -m "$HOME/Library/Application Support/nucleus/models/ggml-base.en.bin"`. Add `--step 0` for discrete segments instead of a rolling window.
3. `whisper-stream` opens an SDL2 window; close it to stop. It needs Microphone permission for the terminal, which prompts on first capture.
4. Clean a recording: `deep-filter -m "$HOME/Library/Application Support/nucleus/models/DeepFilterNet3_onnx.tar.gz" -o out.wav in.wav`.

## harness bridge

WHY: Hermes reads the upstream filename config.yaml; the repo sources are config.yml. `~/.hermes` is a normal local directory. Apply links `config.yaml` as a writable symlink into the per-user overlay. If either `config.yaml` path exists and is not a symlink, apply stops with `exists and is not a symlink; fix manually and re-apply`; move the file aside first so its edits are not lost. Two daily jobs at 12:00 run `nucleus utils hermes-backup full` and `nucleus utils hermes-backup quick`. Full archives land in `~/data/hermes-agent/backups/hermes-backup-full-<ts>.zip` with three kept; quick backups leave native snapshots in `$HERMES_HOME/state-snapshots` under upstream keep 20. To restore, stop the gateway and run `nucleus utils hermes-restore`. It imports the newest full archive and refuses when live `state.db` is newer; pass `--force` to override. Apply runs the same command only when `~/.hermes/state.db` is absent.

Apply installs the `harness-bridge` plugin. To provision a channel once: seal `TELEGRAM_BOT_TOKEN`, or `NTFY_TOPIC` with `NTFY_TOKEN`, or `DISCORD_BOT_TOKEN` in your SOPS file, list it in `src/users/<user>/env-secrets.json` with `consumers: ["hermes-agent"]`, set `platforms.<name>.enabled` in the gateway config, then re-run `nucleus apply`.

Gateway channel credentials live in the SOPS-backed `.env` materialized beside the profile. Hermes reads them from there. Names below come from the pinned Hermes `v2026.9.24` platform manifests and adapters.

| Channel | Environment names | Notes |
| --- | --- | --- |
| Telegram | `TELEGRAM_BOT_TOKEN`, `TELEGRAM_ALLOWED_USERS` | Unknown direct messages get a pairing code; the repo allowlist is empty. |
| Discord | `DISCORD_BOT_TOKEN`, `DISCORD_ALLOWED_USERS`, `DISCORD_ALLOWED_ROLES`, `DISCORD_ALLOWED_CHANNELS` | Slash commands fail closed until an allowlist names a user, role, or channel. |
| ntfy | `NTFY_TOPIC`, `NTFY_TOKEN`, optional `NTFY_SERVER_URL` | Use a private topic and its read token. ntfy has no native user identity. The topic and token are the trust boundary. |

Discord admin IDs for exec approvals go in `platforms.discord.extra.allow_admin_from` in a user overlay. The repo leaves that list empty and `require_admin_for_exec_approval` on, so approval buttons stay unavailable until an admin is named. Fixed allowlists in the gateway profile are empty on purpose. Fill them in a user overlay after the owner has confirmed the paired identity. Do not set any `allow_all_users` flag.

Approval sources default to `["prompt","hermes"]`. Hermes waits 300 seconds and the terminal prompt waits 600 seconds as independent races, so the first answer wins. An all-timeout decision is a typed deny with source `all-timeouts` and reason `all approval sources timed out (hermes 300s, prompt 600s)`. `nucleus config get harness-notify.channels` lists the notification channels; `nucleus config set harness-notify.enable false` stops the bridge on this machine. `nucleus config set harness-approval.enable false` stops approval prompts, including safe-delete confirmations, while notifications stay enabled. The six-field decision contract and native rendering live in `src/users/default/agents/instructions/harness-adapters.reference.md`.

Proof the local Hermes profile with `hermes model`, `hermes chat -q "Reply with exactly: ready"` for a real model call, and `hermes chat -q "Use the shell tool to print the current working directory" -v` for a real tool call. Keep the terminal output.

Proof the gateway with `hermes --profile gateway gateway status`. Send one real Telegram message and one real Discord message from approved accounts, and publish one message to the private ntfy topic. Keep the replies in Telegram and Discord and the delivered ntfy message. Pair unknown senders with `hermes --profile gateway pairing list`, `hermes --profile gateway pairing approve telegram <request-id or code>`, `hermes --profile gateway pairing approve discord <request-id or code>`, then `hermes --profile gateway pairing list` again for pairing state.

Proof a harness approval: trigger a tool call that reaches the gate, run `/harness status` in a Hermes session, answer with `/harness approve <id>` or `/harness deny <id>`, keep the decision output, and read the event with `nucleus logs show harness.events --json`.

If apply fails on `/nix`, collect evidence before choosing a fix: `nucleus apply diagnostics <output-file>`. Keep the written decision on the store-lock holder. Nothing reclaims the store automatically.

Apply and interactive standalone `nucleus svc` ask for sudo authentication once through a controlling terminal and refresh it noninteractively; strict invocations (`nucleus --non-interactive` or `NUCLEUS_NONINTERACTIVE=1`), internal, background, activation, scheduled, and nested callers never prompt and fail clearly without a cached ticket. `nucleus apply` and `nucleus bootstrap` refuse a root caller; bootstrap allows `--force-admin` from an elevated session. A store-lock timeout message means Nix printed the GC lock marker and the wait outlived `NUCLEUS_STORE_LOCK_DEADLINE` (600 seconds by default), so read the last output and use diagnostics rather than assuming the build stalled.

The rules behind those switches and the `/harness` commands are in `.agents/instructions/agents-and-skills.instructions.md`.

## sandboxed rustc

1. Repro the sccache socket bind: `sccache --stop-server && srt -- sccache "$(rustc --print sysroot)/bin/rustc" -vV`.
2. Stopgap without caching: `RUSTC_WRAPPER= cargo build`. It bypasses sccache, so builds are slower and the cache is not populated.
