# Windows manual steps

Steps `nucleus apply` cannot do. Everything else is already converged.

## system

1. Storage Sense runs daily at 12:00 and cleans temporary files plus Recycle Bin items older than 30 days; Downloads cleanup stays disabled, so files there are never deleted. Apply preflight requires 16 GB free on the system drive, and `--min-free-bytes 0` disables only that check.
2. pi reports its sandbox state through the `sandbox` status indicator: `SANDBOX: srt` inside the srt sandbox and `SANDBOX: NONE (unsandboxed)` outside it. Run `/sandbox-status` for the evidence, mode, resolved `rm`, `safe-rm`/`rip` presence, and the `safe-delete` filter's `unproven` setting. The unsandboxed warning is emitted once per process.
3. `nucleus apply` runs as a regular user and raises UAC once only from an interactive console without strict mode; `--params-json` convergence requires Administrator. `nucleus bootstrap` refuses Administrator sessions except `--force-admin`. Strict runs (`nucleus --non-interactive` or `NUCLEUS_NONINTERACTIVE=1`) and runs without a console never raise UAC and fail clearly when elevation is required. The checkout launchers `scripts/bootstrap.ps1` and `scripts/apply.py` accept `--non-interactive` before the command or `apply` and list it in help.

## apps

1. OBS virtual camera: start the virtual camera from OBS and it appears as a DirectShow device in other apps. `obs-virtualcam` ships inside the `OBSProject.OBSStudio` install, so there is nothing to install separately.
2. Chrome Remote Desktop Host is installed declaratively as `Google.ChromeRemoteDesktopHost` (WinGet). To accept connections, finish "Set up remote access" at <https://remotedesktop.google.com/access>. The installer owns the service; apply neither starts nor stops it.
3. Picard: sign in and add the AcoustID API key under Options.
4. Starship is active in every shell and needs a Nerd Font. Apply installs `DEVCOM.JetBrainsMonoNerdFont`, so select it as the terminal font.

## audio processing

1. CamillaDSP captures the default playback device in WASAPI loopback, so this host needs two playback endpoints: applications play into the default one, which CamillaDSP captures, and the processed audio goes to the other. With a single output there is nowhere for the unprocessed stream to go, and `camilladsp-heartbeat` logs a warning instead of feeding the output back into the capture. Set the spare endpoint (HDMI or an unused output) as the default playback device; the shipped configs leave both devices `null` so the heartbeat picks them. The heartbeat is the only writer of those configs: editing them in camillagui binds playback and capture to the same endpoint, which the heartbeat refuses to push, so the daemon keeps the last config it accepted.
   - After an apply on the Windows host, confirm device detection from the daemon's own log: `%LOCALAPPDATA%\nucleus\log\camilladsp-heartbeat\stderr.log` carries a `device_selection` record on the first tick the loop resolves and again whenever the decision changes, naming `config`, `capture`, `default_output`, `target_available`, and `target`. That record is live WASAPI device selection.

## virtualization

1. Apply enables the Hyper-V optional feature, then reboot before running `vagrant up --provider hyperv`, because apply cannot restart the machine itself. Hyper-V is unavailable on Windows Home, so a Home host fails that step with a DISM "feature name is unknown" error and needs an upgrade to Pro.

## secrets and remotes

1. Generate `rclone_config_pass`: `openssl rand -hex 64` into `rclone_config_pass` in `src/secrets/users/<username>.yml`, commit, re-run `nucleus apply`. Delete `%USERPROFILE%\.config\rclone\rclone.conf` first when unencrypted remotes exist.
2. Run `nucleus cloud setup` in PowerShell and complete `rclone config` for GoogleDrive, iCloud, and OneDrive.

## recovery

1. Caddy local-CA trust runs during apply. To redo it, run `caddy trust --address 127.0.0.1:2019` in an elevated PowerShell.
2. Jellyfin admin sign-in failing: in an elevated PowerShell run `sc.exe stop JellyfinServer` and `sc.exe config JellyfinServer start= disabled`, set `<IsStartupWizardCompleted>true</IsStartupWizardCompleted>` to `false` in the server's `config/system.xml`, then run `sc.exe config JellyfinServer start= auto` and `sc.exe start JellyfinServer` and finish the setup wizard at `http://127.0.0.1:8096`, which creates an administrator and marks the flag complete again. An unmarked wizard stays open to the network, which the migration page calls a security risk (<https://jellyfin.org/docs/general/administration/migrate/>), and the wizard is documented at <https://jellyfin.org/docs/general/post-install/setup-wizard/>. Seal that account's `jellyfin_username` and `jellyfin_password` in `src/secrets/users/<username>.yml` and re-run `nucleus apply`. The account declared in `src/users/<username>/jellyfin.json` is the second candidate: when it still exists and only its password drifted, reset it while signed in as the administrator and seal that pair instead, because apply reports the same sign-in failure until the two agree. If you stop after disabling the service, restore it with `sc.exe config JellyfinServer start= auto` and `sc.exe start JellyfinServer` before finishing the wizard.

## speech to text

1. Transcribe a file: `whisper-cli -m "$env:LOCALAPPDATA\nucleus\models\ggml-base.en.bin" -f <audio-file>`.
2. Transcribe live: `whisper-stream -m "$env:LOCALAPPDATA\nucleus\models\ggml-base.en.bin"`. Add `--step 0` for discrete segments instead of a rolling window.
3. `whisper-stream` opens an SDL2 window; close it to stop. Run it from a terminal on the desktop: a PowerShell session outside the interactive desktop session has no microphone and captures nothing.
4. Clean a recording: `deep-filter -m "$env:LOCALAPPDATA\nucleus\models\DeepFilterNet3_onnx.tar.gz" -o out.wav in.wav`.

## harness bridge

WHY: Hermes reads the upstream filename config.yaml; the repo sources are config.yml. `%USERPROFILE%\.hermes` is a normal local directory. Apply links `config.yaml` as a writable symlink into the per-user overlay. If either `config.yaml` path exists and is not a symlink, apply throws `hermes-config: <path> exists and is not a symlink; fix manually and re-apply`; move the file aside first so its edits are not lost. Two daily tasks at 12:00 run `nucleus utils hermes-backup full` and `nucleus utils hermes-backup quick`. Full archives land in `%USERPROFILE%\data\hermes-agent\backups\hermes-backup-full-<ts>.zip` with three kept; quick backups leave native snapshots in `%HERMES_HOME%\state-snapshots` under upstream keep 20. To restore, sign out of the gateway and run `nucleus utils hermes-restore`. It imports the newest full archive and refuses when live `state.db` is newer; pass `--force` to override. Apply runs the same guard only when `%USERPROFILE%\.hermes\state.db` is absent.

Apply writes the gateway as a nucleus-managed HKCU Run value named `nucleus-hermes-gateway`, with the command `hermes --profile gateway gateway run --replace`. It starts when that user logs on, as an HKCU Run value rather than a service, so read it with `Get-ItemProperty 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Run' -Name nucleus-hermes-gateway` and log off and on to pick up a changed command. Apply also enables the `harness-bridge` plugin and deploys the `nucleus.cmd` shim in `%USERPROFILE%\.local\bin` so the harness hooks find `nucleus` on PATH. To provision a channel once: seal `TELEGRAM_BOT_TOKEN`, or `NTFY_TOPIC` with `NTFY_TOKEN`, or `DISCORD_BOT_TOKEN` in your SOPS file, list it in `src/users/<user>/env-secrets.json` with `consumers: ["hermes-agent"]`, set `platforms.<name>.enabled` in the gateway config, then re-run `nucleus apply`.

Gateway channel credentials live in the SOPS-backed `.env` materialized beside the profile. Hermes reads them from there. Names below come from the pinned Hermes `v2026.9.24` platform manifests and adapters.

| Channel | Environment names | Notes |
| --- | --- | --- |
| Telegram | `TELEGRAM_BOT_TOKEN`, `TELEGRAM_ALLOWED_USERS` | Unknown direct messages get a pairing code; the repo allowlist is empty. |
| Discord | `DISCORD_BOT_TOKEN`, `DISCORD_ALLOWED_USERS`, `DISCORD_ALLOWED_ROLES`, `DISCORD_ALLOWED_CHANNELS` | Slash commands fail closed until an allowlist names a user, role, or channel. |
| ntfy | `NTFY_TOPIC`, `NTFY_TOKEN`, optional `NTFY_SERVER_URL` | Use a private topic and its read token. ntfy has no native user identity. The topic and token are the trust boundary. |

Discord admin IDs for exec approvals go in `platforms.discord.extra.allow_admin_from` in a user overlay. The repo leaves that list empty and `require_admin_for_exec_approval` on, so approval buttons stay unavailable until an admin is named. Fixed allowlists in the gateway profile are empty on purpose. Fill them in a user overlay after the owner has confirmed the paired identity. Do not set any `allow_all_users` flag.

Approval sources default to `["prompt","hermes"]`. Hermes waits 300 seconds and the terminal prompt waits 600 seconds as independent races, so the first answer wins. An all-timeout decision is a typed deny with source `all-timeouts` and reason `all approval sources timed out (hermes 300s, prompt 600s)`. `nucleus config get harness-notify.channels` lists the notification channels; `nucleus config set harness-notify.enable false` stops the bridge on this machine, and `nucleus apply --no-user-state-parity` removes the shims entirely. `nucleus config set harness-approval.enable false` stops approval prompts, including safe-delete confirmations, while notifications stay enabled. The six-field decision contract and native rendering live in `src/users/default/agents/instructions/harness-adapters.reference.md`. After an apply, trigger one deletion and confirm the approval prompt waits for Enter rather than accepting a single keypress: it reads `CONIN$` directly, so no unattended run can answer it, and `settings.unproven` defaults to `ask`, which puts that read on the default path for every deletion a harness runs on Windows.

Proof autostart after logon with `Get-ItemProperty 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Run' -Name nucleus-hermes-gateway` and `hermes --profile gateway gateway status`.

Proof the local Hermes profile with `hermes model`, `hermes chat -q "Reply with exactly: ready"` for a real model call, and `hermes chat -q "Use the shell tool to print the current working directory" -v` for a real tool call. Keep the terminal output.

Proof the gateway with `hermes --profile gateway gateway status`. Send one real Telegram message and one real Discord message from approved accounts, and publish one message to the private ntfy topic. Keep the replies in Telegram and Discord and the delivered ntfy message. Pair unknown senders with `hermes --profile gateway pairing list`, `hermes --profile gateway pairing approve telegram <request-id or code>`, `hermes --profile gateway pairing approve discord <request-id or code>`, then `hermes --profile gateway pairing list` again for pairing state.

Proof a harness approval: trigger a tool call that reaches the gate, run `/harness status` in a Hermes session, answer with `/harness approve <id>` or `/harness deny <id>`, keep the decision output, and read the event with `nucleus logs show harness.events --json`.

Cursor ignores remote prompts on Windows (upstream bug), so drive Cursor sessions from macOS or NixOS. The rules behind those switches and the `/harness` commands are in `.agents/instructions/agents-and-skills.instructions.md`.
