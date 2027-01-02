# NixOS manual steps

## Installation

1. Partition the disk, run `mkfs.btrfs` on the root partition, create `@` and `@nix` subvolumes, mount them at `/mnt` and `/mnt/nix`, and run `nixos-install`.
2. Run `sudo nixos-generate-config --dir /tmp/nixos-generate-config`, merge the hardware facts into `hardware/{cpu,gpu,disks}.nix`, and uncomment the `/boot` vfat entry in `hardware/disks.nix`.

## Remote access

1. Install Chrome Remote Desktop Host from Google's Debian package, add your user to `chrome-remote-desktop`, and write `~/.chrome-remote-desktop-session`.
2. Finish Chrome Remote Desktop setup at <https://remotedesktop.google.com/access> and choose an X11 session at login.
3. Enable `services.hermes-agent.gateway` in the host config to receive remote messages.
4. Seal Hermes channel tokens in SOPS, list them under `hermes-agent` in `env-secrets.json`, enable the channel, and re-run `nucleus apply`.
5. Approve unknown Telegram or Discord senders with `hermes --profile gateway pairing approve`.
6. Add `rclone_config_pass` from `openssl rand -hex 64` to `src/secrets/users/<username>.yml`, remove any unencrypted `~/.config/rclone/rclone.conf`, and re-run `nucleus apply`.
7. Run `nucleus cloud setup` and complete `rclone config` for GoogleDrive, iCloud, and OneDrive.

## Sign-in

1. Sign in to Picard and add the AcoustID key under Options.

## Audio

1. Add a Limiter or Compressor under Effects > Output in EasyEffects.
2. Reboot when the `Loopback` device is missing from `arecord -l`.
3. Start `camilladsp` before playing audio or route apps to a `hw:` card.
4. Give `arecord` and `whisper-stream` a non-default capture device.
5. Do not set a CamillaDSP playback device to `default` or the loopback card.

## Recovery

1. Run `sudo caddy trust --address 127.0.0.1:2019` to retrust the local CA.
2. Check that `/var/lib/jellyfin` exists and its PIN file is readable when apply cannot read it, then re-run `nucleus apply`.
3. Move `~/.hermes/config.yaml` aside when it exists as a real file before re-running apply.
4. Stop `hermes-agent.service` and run `nucleus utils hermes-restore` to restore the newest full backup.
