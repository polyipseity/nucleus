# MacBook manual steps

## Permissions

1. Grant Accessibility to BetterDisplay, Chrome Remote Desktop Host, and MiddleClick, and Screen Recording to BetterDisplay and Chrome Remote Desktop Host.
2. Grant Automation to the terminal that runs `nucleus vm setup`.
3. Allow full disk access for remote users in System Settings > General > Sharing > Remote Login > (i).
4. Open Equaliser once and approve its audio driver in System Settings > Privacy & Security > Extensions > Audio Extensions.
5. Run `camilladsp --version`, then approve BlackHole and Microphone in System Settings > Privacy & Security.
6. Start the OBS virtual camera once, then approve its Driver Extension and Camera access in System Settings > Privacy & Security.
7. Launch XQuartz once after apply and approve its first-launch prompts.
8. Grant Microphone permission to the terminal when `whisper-stream` first captures.

## Installation

1. Run `scripts/bootstrap.sh`, reboot when prompted, and re-run it until `/nix` exists.
2. Leave the fuse-t enablement prompt off and do not install a kernel extension for cloud mounts.
3. Install `fuse-t` with `brew install --cask fuse-t`, re-run `nucleus apply`, and remount from Mounty when NTFS mounting reports no provider.
4. Unmount the NTFS volume, run `sudo ntfsfix /dev/diskXsY`, and reconnect after Windows Fast Startup leaves it read-only.
5. Turn off `com.cu4uc.MountyHelper` in Mounty's settings.
6. Install Amphetamine Power Protect by copying its script to `~/Library/Application Scripts/com.if.Amphetamine/` and its sudoers file to `/private/etc/sudoers.d/`, then re-run `nucleus apply`.
7. Sign in to the App Store.
8. Sign in to Picard and add the AcoustID key under Options.
9. Set the battery charge limit to 80 % in System Settings > Battery.
10. Add `rclone_config_pass` from `openssl rand -hex 64` to `src/secrets/users/<username>.yml`, remove any unencrypted `~/.config/rclone/rclone.conf`, and re-run `nucleus apply`.
11. Run `nucleus cloud setup` and complete `rclone config` for GoogleDrive, iCloud, and OneDrive.
12. Seal Hermes channel tokens in SOPS, list them under `hermes-agent` in `env-secrets.json`, enable the channel, and re-run `nucleus apply`.

## Recovery

1. Run `sudo caddy trust --address 127.0.0.1:2019` to retrust the local CA.
2. Check that `/Users/Shared/Jellyfin` exists and its PIN file is readable when apply cannot read it, then re-run `nucleus apply`.
3. Log out and back in when apply reports a sidebar failure.
4. Choose `~/Pictures/wallpapers` in System Settings > Wallpaper > Screen Saver and lock the screen when the lock-screen wallpaper is stale.
5. Set the wallpaper in System Settings and log out when the pre-login wallpaper is stale.
6. Move `~/.hermes/config.yaml` aside when it exists as a real file before re-running apply.
7. Run `nucleus utils hermes-restore` after stopping the gateway to restore the newest full backup.
