# Secret management via per-user SOPS files and activation-time materialization.
{
  config,
  lib,
  nucleusApps,
  pkgs,
  repoRoot,
  ...
}:
let
  currentUsername = config.home.username;
  sshIdentityFile = "~/.ssh/ssh_personal_${currentUsername}";
  sshPrivateKeyPath = "${config.home.homeDirectory}/.ssh/ssh_personal_${currentUsername}";
  sshPublicKeyPath = "${sshPrivateKeyPath}.pub";
  nucleusUserRoot =
    if pkgs.stdenv.hostPlatform.isDarwin then
      "${config.home.homeDirectory}/Library/Application Support/nucleus"
    else
      "${config.home.homeDirectory}/.local/share/nucleus";
  rcloneConfigPassPath = "${nucleusUserRoot}/secrets/rclone-config-pass";
  gitIdentityPath = "${config.home.homeDirectory}/.config/git/identity";
  managedGpgKeysManifest = "${nucleusUserRoot}/managed-gpg-keys";
  managedSshKeyPathsManifest = "${nucleusUserRoot}/managed-ssh-key-paths";
  managedSshKeysManifest = "${nucleusUserRoot}/managed-ssh-keys";
  userSecretFilePath = ../../secrets/users + "/${currentUsername}.yml";
  hasUserSecretFile = builtins.pathExists userSecretFilePath;

  # Spelled once for sops.age.keyFile and the activation call; the shell readers
  # and nucleus.core.sops resolve the same path through the shared SYSTEM root.
  machineAgeKeyPath =
    if pkgs.stdenv.hostPlatform.isDarwin then
      "/Library/Application Support/nucleus/sops/age/machine.txt"
    else
      "/var/lib/nucleus/sops/age/machine.txt";
in
{
  # Derived from /etc/ssh/ssh_host_ed25519_key by
  # nucleus utils secrets derive-host-age-key under the nucleus SYSTEM root.
  # gnupgHome is absent because sops-nix rejects setting both it and keyFile;
  # sshKeyPaths is empty because the host private key is root-only and HM reads
  # the derived identity from keyFile.
  sops.age = {
    keyFile = machineAgeKeyPath;
    sshKeyPaths = [ ];
  };

  # Lets shell.nix and cloud-drives.nix skip their own filesystem check.
  nucleus.rclone.configPassEnabled = hasUserSecretFile;
  nucleus.rclone.configPassSecretPath = lib.mkIf hasUserSecretFile rcloneConfigPassPath;

  programs.ssh = lib.mkIf hasUserSecretFile {
    enable = true;
    enableDefaultConfig = false;
    settings =
      let
        baseSshSettings = {
          IdentityFile = sshIdentityFile;
          AddKeysToAgent = "yes";
          IgnoreUnknown = "UseKeychain";
        }
        // lib.optionalAttrs pkgs.stdenv.hostPlatform.isDarwin { UseKeychain = "yes"; };
      in
      {
        "*" = baseSshSettings;
        "github.com" = baseSshSettings // {
          Hostname = "github.com";
        };
      };
  };

  # Decrypts src/secrets/users/<username>.yml through nucleus_utils.secrets, which
  # writes the per-user payloads where sops-nix secret paths cannot.
  home.activation.materializeUserSecrets = lib.mkIf hasUserSecretFile (
    lib.hm.dag.entryAfter [ "sops-nix" ] ''
      "${nucleusApps.nucleus}/bin/nucleus" utils secrets materialize \
        --repo-root "${repoRoot}" \
        --username "${currentUsername}" \
        --gpg "${pkgs.gnupg}/bin/gpg" \
        --git "${pkgs.git}/bin/git" \
        --ssh-keygen "${pkgs.openssh}/bin/ssh-keygen" \
        --ssh-add "${pkgs.openssh}/bin/ssh-add" \
        --sops "${pkgs.sops}/bin/sops" \
        --host-key-path "/etc/ssh/ssh_host_ed25519_key" \
        --machine-age-key-path "${machineAgeKeyPath}"
    ''
  );

  # Checks every registered SOPS file against every backend, after
  # materializeUserSecrets: materialization sanity (a passphrase-protected
  # SSH key is valid; see nucleus_utils.secret_verify for what the probe cannot
  # prove), GPG key presence, GPG SOPS recipients, personal SSH age recipients,
  # then the machine host key (warning-only).
  home.activation.verifySecretDecryption =
    let
      overlayLib = import ../users/overlay.nix { inherit lib; };
      wallpaperPaths = import ../../nucleus_utils/wallpaper-paths.nix {
        inherit lib;
        repoRoot = ../../../.;
        overlayLib = overlayLib;
      };
      usersRoot = ../../../. + "/src/users";
      managedUserNames = lib.filter (name: name != "default") (
        builtins.attrNames (lib.filterAttrs (_: type: type == "directory") (builtins.readDir usersRoot))
      );
      wallpaperSopsFiles = lib.flatten (
        map (
          userName:
          map (blobName: {
            path = wallpaperPaths.encryptedBlobPath userName blobName;
            displayName = "${userName}/${blobName}";
          }) (wallpaperPaths.listEncryptedWallpaperBlobs userName)
        ) managedUserNames
      );
      allSopsFiles =
        lib.optional hasUserSecretFile {
          path = userSecretFilePath;
          displayName = "${currentUsername}.yml";
        }
        ++ wallpaperSopsFiles;
    in
    lib.mkIf hasUserSecretFile (
      lib.hm.dag.entryAfter [ "materializeUserSecrets" ] ''
        "${nucleusApps.nucleus}/bin/nucleus" utils secrets verify \
          --gpg "${pkgs.gnupg}/bin/gpg" \
          --ssh-to-age "${pkgs.ssh-to-age}/bin/ssh-to-age" \
          --ssh-keygen "${pkgs.openssh}/bin/ssh-keygen" \
          --gnupg-home "${config.home.homeDirectory}/.gnupg" \
          --sops-files '${builtins.toJSON allSopsFiles}' \
          --git-identity "${gitIdentityPath}" \
          --ssh-private-key "${sshPrivateKeyPath}" \
          --ssh-public-key "${sshPublicKeyPath}" \
          --managed-gpg-keys "${managedGpgKeysManifest}" \
          --managed-ssh-key-paths "${managedSshKeyPathsManifest}" \
          --managed-ssh-keys "${managedSshKeysManifest}"
      ''
    );
}
