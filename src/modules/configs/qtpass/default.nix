# QtPass settings baseline, shared across platforms unless the per-user overlay
# overrides them. Returns the merged settings, and the POSIX merge writes them
# through `defaults` on macOS and the QSettings INI file on Linux.
{
  lib,
  pkgs,
  passwordStoreDir,
  qtPassDefaultSettings,
  ...
}:
let
  # check-suppress:config-method: method 3 (merge) -- shared baseline from declarative JSON. The JSON is
  # canonical for both Nix (POSIX merge) and Windows activation, and the
  # settings land in platform-native stores (macOS defaults, Linux INI,
  # Windows registry), so a symlink does not apply.
  qtPassPlatformSettings = lib.optionalAttrs pkgs.stdenv.hostPlatform.isDarwin {
    # Platform exception to the shared baseline.
    hideOnClose = false;
  };

  # Pin gpg to the managed gnupg so QtPass never resolves a garbage-collectable
  # store hash or a system gpg reading a different keyring. Windows resolves it
  # at runtime in Sync-QtPassConfig.ps1, which writes qtpass.json to the registry.
  qtPassManagedSettings = (qtPassDefaultSettings // qtPassPlatformSettings) // {
    gpgExecutable = lib.getExe pkgs.gnupg;
    passStore = "${lib.removeSuffix "/" passwordStoreDir}/";
  };

  # WHY JSON and not command fragments: the merge is one Python step now, so the
  # settings cross the boundary as data. Generated `defaults` and shell command
  # strings would put a second implementation of the platform branching in Nix.
  qtPassManagedSettingsJson = builtins.toJSON qtPassManagedSettings;
in
{
  inherit
    qtPassDefaultSettings
    qtPassManagedSettings
    qtPassManagedSettingsJson
    qtPassPlatformSettings
    ;
}
