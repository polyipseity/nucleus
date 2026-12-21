# src/nucleus_nixos/host/users.nix: Managed user account definition for the NixOS host.
{ username, ... }: {
  users.users.${username} = {
    # networkmanager: allows the user to manage Wi-Fi/VPN without sudo.
    # wheel: grants sudo access.
    # docker: the NixOS daemon module grants this group access to the socket.
    # Source: NixOS users.users option and group membership semantics.
    # https://mynixos.com/nixpkgs/option/users.users
    extraGroups = [
      "docker"
      "networkmanager"
      "wheel"
    ];
    isNormalUser = true;
    # WHY: enables systemd user services to survive logout. Required for
    # hermes-agent gateway (messaging integration that must run 24/7).
    # Affects all user-scoped systemd services, which is correct behavior
    # for services that should persist across sessions.
    linger = true;
  };
}
