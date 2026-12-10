# Decrypts SOPS-encrypted wallpaper blobs from src/users/<user>/wallpapers/encrypted/
# (first-level overlay merge with src/users/default/wallpapers/encrypted/) into
# ~/Pictures/wallpapers/, with a 10-minute rotating slideshow on macOS
# (desktoppr folder mode) and GNOME (wallpaper-gallery.xml). Activation runs
# after gpg-import so the keyring is in place before decryption.
{
  config,
  lib,
  nucleusApps,
  pkgs,
  users ? { },
  ...
}:
let
  repoRoot = ../../.;
  overlayLib = import ./lib/users-overlay.nix { inherit lib; };
  wallpaperPaths = import ./lib/wallpaper-paths.nix {
    inherit lib repoRoot;
    overlayLib = overlayLib;
  };

  managedUserNames = builtins.attrNames users;

  # Path-safe but traceable to the source file.
  sanitizeSecretSuffix =
    value: lib.replaceStrings [ " " "(" ")" "." "-" ] [ "_" "" "" "_" "_" ] value;

  # Shared by secret generation and activation wiring.
  mkWallpaperItemsForUser =
    userName:
    map (
      blobName:
      let
        wallpaperName = lib.removeSuffix ".sops" blobName;
      in
      {
        inherit blobName wallpaperName;
        secretName = "wallpaper_${sanitizeSecretSuffix wallpaperName}_${userName}";
      }
    ) (wallpaperPaths.listEncryptedWallpaperBlobs userName);

  usersWithWallpapers = lib.filter (
    userName: (wallpaperPaths.listEncryptedWallpaperBlobs userName) != [ ]
  ) managedUserNames;

  # Generate wallpaper secrets for a given user.
  mkWallpaperSecretsForUser =
    userName:
    let
      items = mkWallpaperItemsForUser userName;
    in
    lib.listToAttrs (
      map (item: {
        name = item.secretName;
        value = {
          format = "binary";
          mode = "0400";
          sopsFile = builtins.path {
            path = wallpaperPaths.encryptedBlobPath userName item.blobName;
            name = "wallpaper-${sanitizeSecretSuffix item.blobName}";
          };
        };
      }) items
    );

  # Generate wallpaper secrets for all managed users with overlay wallpapers.
  wallpaperSecrets = lib.foldl' lib.recursiveUpdate { } (
    map mkWallpaperSecretsForUser usersWithWallpapers
  );

  currentUsername = config.home.username;
  currentUserHome = config.home.homeDirectory;

  # For the current user's merged overlay.
  wallpaperItemsForCurrentUser = mkWallpaperItemsForUser currentUsername;

  hasEncryptedWallpapers = (wallpaperPaths.listEncryptedWallpaperBlobs currentUsername) != [ ];
  hasUnencryptedWallpapers = (wallpaperPaths.listUnencryptedWallpaperFiles currentUsername) != [ ];

  # Lazy so Linux evaluation never instantiates the darwin-only package.
  desktopprBinPath =
    if pkgs.stdenv.hostPlatform.isDarwin then "${pkgs.desktoppr}/bin/desktoppr" else "";

  activationBundle = pkgs.callPackage ./lib/script-tree.nix { };
in
{
  assertions = [
    {
      assertion = hasEncryptedWallpapers || hasUnencryptedWallpapers;
      message = "wallpapers: current user has no managed wallpaper sources in the user overlay.";
    }
  ];

  sops.secrets = wallpaperSecrets;

  home.activation.provisionWallpapers = lib.hm.dag.entryAfter [ "sops-nix" ] ''
    "${activationBundle}/src/scripts/configs/provision-wallpaper.sh" \
      "${if pkgs.stdenv.hostPlatform.isDarwin then "1" else "0"}" \
      "${currentUserHome}/Pictures/wallpapers" \
      "${desktopprBinPath}" \
      "${pkgs.coreutils}" \
      "${currentUsername}" \
      "${config.sops.defaultSymlinkPath}" \
      '${
        builtins.toJSON (
          map (item: {
            secretName = item.secretName;
            wallpaperName = item.wallpaperName;
          }) wallpaperItemsForCurrentUser
        )
      }' \
      "${pkgs.jq}/bin/jq" \
      "${pkgs.python3}/bin/python3" \
      "${nucleusApps.nucleus-utils}/bin/nucleus-utils"
  '';
}
