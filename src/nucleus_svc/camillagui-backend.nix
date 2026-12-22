# CamillaDSP web GUI config. Defines the HTTPS proxy virtual host here;
# user-level config deployment happens via Home Manager in src/nucleus/home.nix.
# Service-manager-specific definitions live in src/nucleus_macos/host/ and src/nucleus_nixos/host/.
{
  config =
    let
      servicesJSON = builtins.fromJSON (builtins.readFile ./services.json);
    in
    {
      nucleus.httpsProxy.virtualHosts.camillagui = {
        listenPort = servicesJSON.camillagui-backend.network.https.port;
        upstreamPort = servicesJSON.camillagui-backend.network.default.port;
      };
    };
}
