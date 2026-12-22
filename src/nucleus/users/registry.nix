# src/nucleus/users/registry.nix: Assemble per-user registry records from
# src/users/<username>/ domain JSON files with src/users/default/ fallback.
#
# Host-keyed fields (homeDirectory, localPath, target, enable) resolve to scalars
# for the requested hostName; symlinks.targets maps are left intact.
#
# Merge contract: lib.recursiveUpdate, so a user override of an array field
# REPLACES the default list wholesale. Intended, do not change it to a union.
{
  lib,
  repoRoot,
  hostName,
}:
let
  hp = import ../config/host-platform.nix { };

  hostKeys = hp.hostKeys;

  usersRoot = repoRoot + "/src/users";

  readDirNames =
    path: builtins.attrNames (lib.filterAttrs (_: t: t == "directory") (builtins.readDir path));

  userNames = lib.filter (name: name != "default") (readDirNames usersRoot);

  readJsonFile =
    path:
    if builtins.pathExists path then
      removeAttrs (builtins.fromJSON (builtins.readFile path)) [ "$schema" ]
    else
      { };

  # Deep-merge a user domain over the default via lib.recursiveUpdate.
  # Attrs recurse; when both sides hold a list the user list replaces the
  # default wholesale, never element-wise. Do not turn this into a union.
  mergeRecords = default: user: lib.recursiveUpdate default user;

  isHostMap =
    value:
    builtins.isAttrs value
    && value != { }
    && builtins.all (name: builtins.elem name hostKeys) (builtins.attrNames value);

  resolveHostValue =
    value:
    if isHostMap value then
      if builtins.hasAttr hostName value then
        value.${hostName}
      else
        builtins.throw "src/nucleus/users/registry.nix: host map missing key '${hostName}'"
    else
      value;

  resolveHostScalar =
    value: if builtins.isAttrs value && isHostMap value then resolveHostValue value else value;

  resolveCloudDriveItem =
    item:
    item
    // lib.optionalAttrs (item ? localPath) {
      localPath = resolveHostScalar item.localPath;
    }
    // lib.optionalAttrs (item ? enable) {
      enable = resolveHostScalar item.enable;
    }
    // lib.optionalAttrs (item ? readWrite) {
      readWrite = resolveHostScalar item.readWrite;
    }
    // lib.optionalAttrs (item ? fallbackTimer && builtins.isAttrs item.fallbackTimer) {
      fallbackTimer =
        item.fallbackTimer
        // lib.optionalAttrs (item.fallbackTimer ? enable) {
          enable = resolveHostScalar item.fallbackTimer.enable;
        };
    };

  resolveCloudDrives =
    cloudDrives:
    cloudDrives
    // {
      mounts = map resolveCloudDriveItem (cloudDrives.mounts or [ ]);
      replicas = map resolveCloudDriveItem (cloudDrives.replicas or [ ]);
      replicaGc = cloudDrives.replicaGc or { };
    };

  resolveDevRepos =
    devRepos:
    devRepos
    // {
      repositories = map (
        repo:
        repo
        // lib.optionalAttrs (repo ? target) {
          target = resolveHostScalar repo.target;
        }
      ) (devRepos.repositories or [ ]);
    };

  resolveProfile =
    profile:
    profile
    // lib.optionalAttrs (profile ? homeDirectory) {
      homeDirectory = resolveHostValue profile.homeDirectory;
    };

  loadDomain = username: fileName: readJsonFile (usersRoot + "/${username}/${fileName}");

  # Merge default over user via mergeRecords: user wins, arrays replaced wholesale.
  loadMergedDomain =
    username: fileName: mergeRecords (loadDomain "default" fileName) (loadDomain username fileName);

  assembleUser =
    username:
    let
      profile = resolveProfile (loadMergedDomain username "profile.json");
      cloudDrives = resolveCloudDrives (loadMergedDomain username "cloud-drives.json");
      symlinks = (loadMergedDomain username "symlinks.json").symlinks or [ ];
      devRepos = resolveDevRepos (loadMergedDomain username "dev-repos.json");
      envVars = loadMergedDomain username "env-vars.json";
      # Users declare their own consumer-scoped secrets here, separate from the
      # system catalog in src/nucleus/environment/env-secrets.json, and override the
      # default list wholesale like every other domain.
      envSecrets = loadMergedDomain username "env-secrets.json";
      iCloudExclusions = loadMergedDomain username "icloud-exclusions.json";
      jellyfin = loadMergedDomain username "jellyfin.json";
      passwordStore = loadMergedDomain username "password-store.json";
      services = loadMergedDomain username "services.json";
      vmGuest = loadMergedDomain username "vm-guest.json";
      windows = loadMergedDomain username "windows.json";
    in
    {
      inherit (profile) isPrimary;
      homeDirectory = profile.homeDirectory or null;
      cloudDrives = {
        inherit (cloudDrives) mounts replicas replicaGc;
      };
      inherit symlinks;
      devRepos = {
        inherit (devRepos)
          enable
          gitHubUsername
          repositories
          submoduleDirectories
          ;
      };
      envVars = envVars;
      envSecrets = { inherit (envSecrets) secrets; };
      iCloudExclusions = {
        inherit (iCloudExclusions) excludedDirNames managedRoots;
      };
      jellyfin = {
        inherit (jellyfin) accounts libraries;
      };
      passwordStore = {
        inherit (passwordStore) path;
      };
      services = services;
      vmGuest = {
        inherit (vmGuest) passwordSecretKey usernameSecretKey;
      };
      dscConfigFiles = windows.dscConfigFiles or [ ];
      description = windows.description or "";
    };

in
lib.genAttrs userNames assembleUser
