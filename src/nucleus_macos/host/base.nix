# src/nucleus_macos/host/base.nix - Fundamental nix-darwin settings for the MacBook host.
{ username, ... }:
let
  spacePolicy = import ../../nucleus/config/nix/space-policy.nix;
  nixSpacePolicy = spacePolicy.mkNixSpacePolicy spacePolicy.policy;
  generatedSpacePolicy = "max-free = ${toString nixSpacePolicy.max-free}\nmin-free = ${toString nixSpacePolicy.min-free}";
  spacePolicyMarker = "# max-free and min-free are generated from src/nucleus/space-policy.json by src/nucleus_macos/host/base.nix.";
in
{
  # Determin manages its own daemon and install lifecycle, so nix-darwin's Nix
  # management would conflict.
  nix.enable = false;

  # Rosetta covers x86_64-darwin binaries on Apple Silicon; the machines file
  # from linux-builder.nix routes aarch64-linux derivations to the builder VM.
  # WHY: builders-use-substitutes lets the VM fetch from the binary cache instead
  # of pulling every byte through the MacBook. Determin includes nix.custom.conf
  # from nix.conf, so the file stays managed even with nix.enable = false.
  environment.etc."nix/nix.custom.conf".text =
    builtins.replaceStrings
      [
        "__USERNAME__"
        spacePolicyMarker
      ]
      [
        username
        generatedSpacePolicy
      ]
      # check-suppress:config-method: method 2 (read-only) -- Nix daemon overwrites nix.custom.conf on restart -- a writable symlink would lose managed settings.
      (builtins.readFile ../../nucleus/config/nix/nix.custom.MacBook.conf);

  # nix-darwin v5+ needs an explicit primary user for single-user tooling.
  system.primaryUser = username;
  system.stateVersion = 4;
}
