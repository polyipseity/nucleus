# tests/src/nucleus/users/users-registry-tests.nix: src/nucleus/users/registry.nix loader and platform resolution.

let
  fixtures = import ../../../fixtures { };
  inherit (fixtures) fixtureUsername loadFixtureRegistry;

  usersMacBook = loadFixtureRegistry "MacBook";
  usersWindows = loadFixtureRegistry "Windows";
  usersNixOS = loadFixtureRegistry "NixOS";

  inherit (import ../../../lib.nix) assert';

  userNames = builtins.attrNames usersMacBook;
  fixtureUser = usersMacBook.${fixtureUsername};

  googleDriveReplica =
    replica: builtins.head (builtins.filter (entry: (entry.id or "") == "GoogleDrive") replica);

  icloudReplica =
    replica: builtins.head (builtins.filter (entry: (entry.id or "") == "iCloud") replica);

  test_discovers_fixture_user = assert' (builtins.elem fixtureUsername userNames) "src/nucleus/users/registry.nix must discover test-user from fixture src/users/";

  test_assembles_env_secrets_domain =
    let
      fixtureNames =
        map (s: s.name)
          (builtins.fromJSON (
            builtins.readFile ../../../fixtures/user-registry/src/users/test-user/env-secrets.json
          )).secrets;
      defaultNames =
        map (s: s.name)
          (builtins.fromJSON (builtins.readFile ../../../../src/users/default/env-secrets.json)).secrets;
      mergedNames = map (s: s.name) fixtureUser.envSecrets.secrets;
    in
    assert'
      (mergedNames == fixtureNames && builtins.all (n: !(builtins.elem n defaultNames)) mergedNames)
      "src/nucleus/users/registry.nix must expose the per-user env-secrets domain with the user list replacing the default wholesale";

  test_excludes_default_dir = assert' (
    !(builtins.elem "default" userNames)
  ) "src/nucleus/users/registry.nix must not treat default/ as a user";

  test_merges_default_and_user_profile = assert' (
    fixtureUser.isPrimary == true && fixtureUser.homeDirectory == "/Users/test-user"
  ) "src/nucleus/users/registry.nix must merge profile.json default + test-user overrides";

  test_resolves_cloud_drive_local_path_per_platform = assert' (
    let
      mounts = usersMacBook.${fixtureUsername}.cloudDrives.mounts;
      googleDrive = builtins.head (builtins.filter (m: (m.id or "") == "GoogleDrive") mounts);
    in
    googleDrive.localPath == "clouds/GoogleDrive"
    &&
      (googleDriveReplica usersWindows.${fixtureUsername}.cloudDrives.replicas).localPath
      == "clouds\\GoogleDriveReplica"
  ) "src/nucleus/users/registry.nix must resolve host-keyed cloud drive localPath values";

  test_resolves_replica_enable_per_platform =
    assert'
      (
        (googleDriveReplica usersMacBook.${fixtureUsername}.cloudDrives.replicas).enable == false
        && (googleDriveReplica usersWindows.${fixtureUsername}.cloudDrives.replicas).enable == false
      )
      "src/nucleus/users/registry.nix must resolve replica enable flags from default cloud-drives policy";

  test_resolves_replica_readwrite_per_platform = assert' (
    (icloudReplica usersMacBook.${fixtureUsername}.cloudDrives.replicas).readWrite == true
    && (icloudReplica usersWindows.${fixtureUsername}.cloudDrives.replicas).readWrite == false
  ) "src/nucleus/users/registry.nix must resolve host-keyed replica readWrite flags";

  test_assembles_vm_guest_domain = assert' (
    fixtureUser.vmGuest.usernameSecretKey == "vm_guest_username"
    && fixtureUser.vmGuest.passwordSecretKey == "vm_guest_password"
  ) "src/nucleus/users/registry.nix must assemble vmGuest from src/users/<username>/vm-guest.json";

  test_assembles_windows_dsc_config_files = assert' (
    builtins.elem "env.dsc.yml" usersWindows.${fixtureUsername}.dscConfigFiles
    && builtins.elem "wallpaper.dsc.yml" usersWindows.${fixtureUsername}.dscConfigFiles
  ) "src/nucleus/users/registry.nix must expose dscConfigFiles from windows.json on Windows";

  test_password_store_path_available = assert' (
    usersNixOS.${fixtureUsername}.passwordStore.path == "~/fixture/passwords"
  ) "src/nucleus/users/registry.nix must merge password-store.json for env-secrets consumers";

  # Wholesale-array replacement: a user override of an array field must REPLACE
  # the default list entirely (lib.recursiveUpdate semantics), not union with it.
  test_user_array_override_replaces_wholesale =
    assert'
      (
        let
          exclusions = fixtureUser.iCloudExclusions.excludedDirNames;
        in
        # The fixture overrides with 8 entries (a realistic subset).
        # Default-only entries must be absent; proves no element-wise union occurred.
        builtins.length exclusions == 8
        && builtins.elem "node_modules" exclusions
        && builtins.elem "target" exclusions
        && builtins.elem ".venv" exclusions
        && builtins.elem ".hypothesis" exclusions
        && builtins.elem "__pycache__" exclusions
        # dist is in the default but NOT in the fixture: proves wholesale replacement.
        && !(builtins.elem "dist" exclusions)
      )
      "src/nucleus/users/registry.nix must replace default array wholesale (not union) on user override";

  allTests = [
    test_discovers_fixture_user
    test_excludes_default_dir
    test_merges_default_and_user_profile
    test_resolves_cloud_drive_local_path_per_platform
    test_resolves_replica_enable_per_platform
    test_resolves_replica_readwrite_per_platform
    test_assembles_vm_guest_domain
    test_assembles_windows_dsc_config_files
    test_password_store_path_available
    test_user_array_override_replaces_wholesale
    # The per-user secret catalog is a user registry domain like any other, so its
    # array field follows the same wholesale-replacement contract. The fixture's
    # src/users/default symlink points at the real default catalog, which is
    # non-empty, so an element-wise union would leak default-only names in.
    test_assembles_env_secrets_domain
  ];
in
builtins.seq (builtins.deepSeq allTests null) {
  success = true;
  testCount = builtins.length allTests;
  message = "All ${toString (builtins.length allTests)} users-registry tests passed";
}
