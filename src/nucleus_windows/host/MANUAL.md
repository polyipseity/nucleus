# Windows manual steps

## Remote access

1. Finish Chrome Remote Desktop setup at <https://remotedesktop.google.com/access>.
2. Seal Hermes channel tokens in SOPS, list them under `hermes-agent` in `env-secrets.json`, enable the channel, and re-run `nucleus apply`.
3. Approve unknown Telegram or Discord senders with `hermes --profile gateway pairing approve`.
4. Add `rclone_config_pass` from `openssl rand -hex 64` to `src/secrets/users/<username>.yml`, remove any unencrypted `%USERPROFILE%\.config\rclone\rclone.conf`, and re-run `nucleus apply`.
5. Run `nucleus cloud setup` in PowerShell and complete `rclone config` for GoogleDrive, iCloud, and OneDrive.
6. Drive Cursor sessions from macOS or NixOS.

## Sign-in

1. Sign in to Picard and add the AcoustID key under Options.

## Virtualization

1. Reboot after the first apply, then run `vagrant up --provider hyperv`.
2. Upgrade Windows Home to Pro to enable Hyper-V.

## Audio

1. Set a spare playback endpoint or HDMI output as the default device for CamillaDSP loopback.
2. Run `whisper-stream` from a terminal on the desktop so it can capture the microphone.

## Host settings

1. Select JetBrainsMono Nerd Font in the terminal.

## Recovery

1. Run `caddy trust --address 127.0.0.1:2019` in an elevated PowerShell.
2. Check that `%ProgramData%\Jellyfin` exists and its PIN file is readable when apply cannot read it, then re-run `nucleus apply`.
3. Move `%USERPROFILE%\.hermes\config.yaml` aside when it exists as a real file before re-running apply.
4. Sign out of the gateway and run `nucleus utils hermes-restore` to restore the newest full backup.
