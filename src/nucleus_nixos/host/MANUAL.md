# NixOS manual steps

Steps `nucleus apply` cannot do. Everything else is already converged.

## first install

1. Partition the disk, `mkfs.btrfs` the root partition, `btrfs subvolume create @` and `btrfs subvolume create @nix`, mount `@` at `/mnt` and `@nix` at `/mnt/nix`, then run `nixos-install`. `src/nucleus_nixos/host/hardware/disks.nix` declares the layout.
2. `sudo nixos-generate-config --dir /tmp/nixos-generate-config`, then merge the host-specific facts (filesystem UUIDs, EFI `/boot`, swap, kernel modules, device paths) into `src/nucleus_nixos/host/hardware/{cpu,gpu,disks}.nix` and uncomment the `/boot` vfat entry. Rebuild to confirm nothing dangles.

## apps

1. Chrome Remote Desktop Host has no nixpkgs package (nixpkgs #34084, closed as not planned). Install Google's Debian package, add your user to the `chrome-remote-desktop` group, write `~/.chrome-remote-desktop-session`, then finish "Set up remote access" at <https://remotedesktop.google.com/access>. Log in through an X11 session: a Wayland login connects the host to a black screen.
2. WhatsApp has no Linux client; use WhatsApp Web. The `apps.json` entry is intentionally `omitted`.
3. Picard: sign in and add the AcoustID API key under Options.
4. EasyEffects: add a Limiter or Compressor under Effects > Output to cap volume. Presets come from <https://github.com/Digitalone1/EasyEffects-Presets>, cloned into `~/.local/share/easyeffects/output/`.
5. CamillaDSP loopback: `arecord -l | grep Loopback`. Missing after apply means a reboot is needed.
6. The ALSA default routes into the loopback, so audio is silent while `camilladsp` is stopped: start `camilladsp`, or point the app at a `hw:` card. The loopback takes one client at a time and does not mix. The same node serves capture, so a recorder that opens `default` reads the loopback instead: give `arecord` the card (`arecord -D hw:CARD=<card>`) and `whisper-stream` a capture id that is not the default (`whisper-stream --capture <id>`); `arecord -l` lists the cards.
7. Do not set a config's playback device to `default` or to the loopback card: both resolve back into the card the config captures from, so its own output returns as input. The shipped configs leave playback `null` on purpose, which is what lets the heartbeat choose the card.

## system

1. pi reports its sandbox state through the `sandbox` status indicator: `SANDBOX: srt` inside the srt sandbox and `SANDBOX: NONE (unsandboxed)` outside it. Run `/sandbox-status` for the evidence, mode, resolved `rm`, `safe-rm`/`rip` presence, and the `safe-delete` filter's `unproven` setting. The unsandboxed warning is emitted once per process.

## secrets and remotes

1. Generate `rclone_config_pass`: `openssl rand -hex 64` into `rclone_config_pass` in `src/secrets/users/<username>.yml`, commit, re-run `nucleus apply`. Delete `~/.config/rclone/rclone.conf` first when unencrypted remotes exist.
2. Run `nucleus cloud setup` and complete `rclone config` for GoogleDrive, iCloud, and OneDrive.

## recovery

1. Caddy local-CA trust runs during apply. To redo it: `sudo caddy trust --address 127.0.0.1:2019`.
2. LiteLLM returning HTTP 429/500 (`Missing credentials`, `No deployments available`) on every `default` request means the daemon was built with no `KEYFILE:ENVVAR` pairs, usually because `src/nucleus/config/env-secrets.nix` is out of sync with the decrypted SOPS secrets. Check `systemctl cat litellm.service | grep ExecStart`, then run `nucleus apply` and `nucleus svc restart litellm`. `ai.nix` fails eval first when the catalog declares keys that resolve to nothing.
3. Activation runs the Python tools from the sealed store path built in `src/nucleus/config/python-env.nix`, so a broken user environment cannot break activation. A failing build leaves the active generation untouched, so recovery is a plain rebuild or rollback with no Python setup.
4. Apply requires 16 GB free on the filesystem holding the Nix store; `--min-free-bytes 0` disables only that disk-space check while connectivity, secrets, log, and store checks still run.
5. Jellyfin admin sign-in failing: stop the server with `nucleus svc stop jellyfin --disable`, set `<IsStartupWizardCompleted>true</IsStartupWizardCompleted>` to `false` with `sudo sed -i '/IsStartupWizardCompleted/s/true/false/' /var/lib/jellyfin/config/system.xml`, start it with `nucleus svc start jellyfin --enable`, then finish the setup wizard at `http://127.0.0.1:8096`, which creates an administrator and marks the flag complete again. An unmarked wizard stays open to the network, which the migration page calls a security risk (<https://jellyfin.org/docs/general/administration/migrate/>), and the wizard is documented at <https://jellyfin.org/docs/general/post-install/setup-wizard/>. Seal that account's `jellyfin_username` and `jellyfin_password` in `src/secrets/users/<username>.yml` and re-run `nucleus apply`. The account declared in `src/users/<username>/jellyfin.json` is the second candidate: when it still exists and only its password drifted, reset it while signed in as the administrator and seal that pair instead, because apply reports the same sign-in failure until the two agree.

## speech to text

1. Transcribe a file: `whisper-cli -m ~/.local/share/nucleus/models/ggml-base.en.bin -f <audio-file>`.
2. Transcribe live: `whisper-stream -m ~/.local/share/nucleus/models/ggml-base.en.bin`. Add `--step 0` for discrete segments instead of a rolling window.
3. `whisper-stream` opens an SDL2 window; close it to stop. It opens a capture device of its own through ALSA, since this host runs no PipeWire, so a missing or wrong source is an ALSA device question: `arecord -l` lists what is available.
4. Clean a recording: `deep-filter -m ~/.local/share/nucleus/models/DeepFilterNet3_onnx.tar.gz -o out.wav in.wav`.

## harness bridge

WHY: Hermes reads the upstream filename config.yaml; the repo sources are config.yml. `~/.hermes` is a normal local directory. Apply links `config.yaml` as a writable symlink into the per-user overlay. If either `config.yaml` path exists and is not a symlink, apply stops with `exists and is not a symlink; fix manually and re-apply`; move the file aside first so its edits are not lost. Two daily user timers at 12:00 run `nucleus utils hermes-backup full` and `nucleus utils hermes-backup quick`. Full archives land in `~/data/hermes-agent/backups/hermes-backup-full-<ts>.zip` with three kept; quick backups leave native snapshots in `$HERMES_HOME/state-snapshots` under upstream keep 20. To restore, stop `hermes-agent.service` and run `nucleus utils hermes-restore`. It imports the newest full archive and refuses when live `state.db` is newer; pass `--force` to override. Apply runs the same command only when `~/.hermes/state.db` is absent.

Set `services.hermes-agent.gateway.enable = true` for this host, otherwise nothing can arrive remotely; apply enables the `harness-bridge` plugin and runs the gateway as a user service. To provision a channel once: seal `TELEGRAM_BOT_TOKEN`, or `NTFY_TOPIC` with `NTFY_TOKEN`, or `DISCORD_BOT_TOKEN` in your SOPS file, list it in `src/users/<user>/env-secrets.json` with `consumers: ["hermes-agent"]`, set `platforms.<name>.enabled` in the gateway config, then re-run `nucleus apply`. Check the gateway with `systemctl --user status hermes-agent`.

Gateway channel credentials live in the SOPS-backed `.env` materialized beside the profile. Hermes reads them from there. Names below come from the pinned Hermes `v2026.9.24` platform manifests and adapters.

| Channel | Environment names | Notes |
| --- | --- | --- |
| Telegram | `TELEGRAM_BOT_TOKEN`, `TELEGRAM_ALLOWED_USERS` | Unknown direct messages get a pairing code; the repo allowlist is empty. |
| Discord | `DISCORD_BOT_TOKEN`, `DISCORD_ALLOWED_USERS`, `DISCORD_ALLOWED_ROLES`, `DISCORD_ALLOWED_CHANNELS` | Slash commands fail closed until an allowlist names a user, role, or channel. |
| ntfy | `NTFY_TOPIC`, `NTFY_TOKEN`, optional `NTFY_SERVER_URL` | Use a private topic and its read token. ntfy has no native user identity. The topic and token are the trust boundary. |

Discord admin IDs for exec approvals go in `platforms.discord.extra.allow_admin_from` in a user overlay. The repo leaves that list empty and `require_admin_for_exec_approval` on, so approval buttons stay unavailable until an admin is named. Fixed allowlists in the gateway profile are empty on purpose. Fill them in a user overlay after the owner has confirmed the paired identity. Do not set any `allow_all_users` flag.

Approval sources default to `["prompt","hermes"]`. Hermes waits 300 seconds and the terminal prompt waits 600 seconds as independent races, so the first answer wins. An all-timeout decision is a typed deny with source `all-timeouts` and reason `all approval sources timed out (hermes 300s, prompt 600s)`. `nucleus config get harness-notify.channels` lists the notification channels; `nucleus config set harness-notify.enable false` stops the bridge on this machine. `nucleus config set harness-approval.enable false` stops approval prompts, including safe-delete confirmations, while notifications stay enabled. The six-field decision contract and native rendering live in `src/users/default/agents/instructions/harness-adapters.reference.md`.

Proof the local Hermes profile with `hermes model`, `hermes chat -q "Reply with exactly: ready"` for a real model call, and `hermes chat -q "Use the shell tool to print the current working directory" -v` for a real tool call. Keep the terminal output.

Proof the gateway with `systemctl --user status hermes-agent` and `hermes --profile gateway gateway status`. Send one real Telegram message and one real Discord message from approved accounts, and publish one message to the private ntfy topic. Keep the replies in Telegram and Discord and the delivered ntfy message. Pair unknown senders with `hermes --profile gateway pairing list`, `hermes --profile gateway pairing approve telegram <request-id or code>`, `hermes --profile gateway pairing approve discord <request-id or code>`, then `hermes --profile gateway pairing list` again for pairing state.

Proof a harness approval: trigger a tool call that reaches the gate, run `/harness status` in a Hermes session, answer with `/harness approve <id>` or `/harness deny <id>`, keep the decision output, and read the event with `nucleus logs show harness.events --json`.

If apply fails on `/nix`, collect evidence before choosing a fix: `nucleus apply diagnostics <output-file>`. Keep the written decision on the store-lock holder. Nothing reclaims the store automatically.

Apply and interactive standalone `nucleus svc` ask for sudo authentication once through a controlling terminal and refresh it noninteractively; strict invocations (`nucleus --non-interactive` or `NUCLEUS_NONINTERACTIVE=1`), internal, background, activation, scheduled, and nested callers never prompt and fail clearly without a cached ticket. `nucleus apply` and `nucleus bootstrap` refuse a root caller; bootstrap allows `--force-admin` from an elevated session. A store-lock timeout message means Nix printed the GC lock marker and the wait outlived `NUCLEUS_STORE_LOCK_DEADLINE` (600 seconds by default), so read the last output and use diagnostics rather than assuming the build stalled.

The rules behind those switches and the `/harness` commands are in `.agents/instructions/agents-and-skills.instructions.md`.
