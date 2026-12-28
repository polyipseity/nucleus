# src/nucleus_nixos/host/camilladsp.nix - CamillaDSP daemon and config heartbeat. Both run
# as the primary user to reach ~/.config/camilladsp/, which Home Manager deploys
# via src/nucleus/home.nix. The daemon is a system service, the heartbeat a systemd
# USER service. Both log to journald like every other NixOS service.
{
  lib,
  nucleusApps,
  username,
  ...
}:

let
  servicesJSON = builtins.fromJSON (builtins.readFile ../../nucleus_svc/services.json);
  wsPort = toString servicesJSON.camilladsp.network.websocket.port;

  commands = import ../../nucleus_svc/service-commands.nix { inherit nucleusApps; };
in
{
  systemd.services.camilladsp = {
    description = "CamillaDSP audio processor with websocket API";
    environment.NUCLEUS_NONINTERACTIVE = "1";
    after = [
      "network-online.target"
      "sound.target"
    ];
    wants = [
      "network-online.target"
      "sound.target"
    ];
    # Only the state dir: the daemon logs to journald, so there is no
    # file capture target to create.
    preStart = ''
      mkdir -p '%h/.local/state/camilladsp'
    '';
    serviceConfig = {
      Type = "simple";
      User = username;
      ExecStart = lib.escapeShellArgs (
        commands.camilladspRun
        ++ [
          "--port"
          (toString wsPort)
        ]
      );
      Restart = "always";
      WorkingDirectory = "%h";
    };
    wantedBy = [ "default.target" ];
  };

  # WHY a systemd USER service: the heartbeat only pushes a per-user config file and
  # speaks to a loopback websocket, so it needs no system-level capability, which
  # matches the macOS launchd agent and the Windows per-user task scope. Two
  # consequences, both intentional: it cannot order against camilladsp.service
  # (system units are invisible to user managers) so it skips its tick when the
  # daemon is absent, and it is deliberately NOT set to linger, so it starts with
  # the session rather than at boot. Do not enable linger.
  # WHY no StandardOutput/StandardError: NixOS services log to journald
  # (src/nucleus/posix/logging.nix); file pairs are the macOS and Windows rule.
  systemd.user.services.camilladsp-heartbeat = {
    description = "CamillaDSP config heartbeat";
    environment.NUCLEUS_NONINTERACTIVE = "1";
    serviceConfig = {
      Type = "simple";
      Restart = "always";
      ExecStart = lib.escapeShellArgs (
        commands.camilladspHeartbeat
        ++ [
          "--port"
          (toString wsPort)
        ]
      );
    };
    wantedBy = [ "default.target" ];
  };
}
