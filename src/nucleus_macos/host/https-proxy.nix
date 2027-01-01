# src/nucleus_macos/host/https-proxy.nix: HTTPS proxy launchd service.
#
# Service-manager-specific fragment imported alongside the shared module.
# The shared option definitions are in src/nucleus/config/https-proxy.nix.
{
  config,
  lib,
  nucleusApps,
  pkgs,
  username,
  ...
}:

let
  servicesJSON = builtins.fromJSON (builtins.readFile ../../nucleus_svc/services.json);
  caddyAdminAddr = "${servicesJSON.caddy.network.admin.host}:${toString servicesJSON.caddy.network.admin.port}";
  cfg = config.nucleus.httpsProxy;

  # Generate a Caddyfile from all configured virtual hosts.
  caddyfile = pkgs.writeText "https-proxy.Caddyfile" (
    let
      globalConfig = ''
        {
          admin ${caddyAdminAddr}
          auto_https disable_redirects
        }
      '';

      virtualHostConfigs = lib.mapAttrsToList (_name: vh: ''
        https://${vh.hostname}:${toString vh.listenPort} {
          bind 127.0.0.1 ::1
          tls internal
          reverse_proxy ${vh.upstreamHost}:${toString vh.upstreamPort}
        ${lib.optionalString (vh.extraConfig != "") (
          lib.concatMapStringsSep "\n" (line: "  ${line}") (lib.splitString "\n" vh.extraConfig)
        )}
        }
      '') cfg.virtualHosts;
    in
    globalConfig + "\n" + builtins.concatStringsSep "\n" virtualHostConfigs
  );

  systemLogDir = config.nucleus.logging.systemLogDir;

  envVars = import ../../nucleus/config/env-secrets.nix {
    inherit
      config
      pkgs
      lib
      username
      ;
    hostName = "MacBook";
  };
  resolveValue = name: envVars.resolveValue name "MacBook";
  managedPaths = import ../../nucleus/config/managed-paths.nix { inherit pkgs; };
  daemonEnv = lib.filterAttrs (_name: value: value != null) {
    NIX_SSL_CERT_FILE = resolveValue "NIX_SSL_CERT_FILE";
    NUCLEUS_HOST = resolveValue "NUCLEUS_HOST";
    NUCLEUS_SYSTEM_LOG_DIR = systemLogDir;
    # WHY: launchd hands a job PATH=/usr/bin:/bin:/usr/sbin:/sbin, so the bare
    # `caddy` on this job's command line was never found and the job
    # crash-looped with exit 1.
    PATH = managedPaths.toLaunchctlConfigPath "/Users/${username}";
  };
in
{
  launchd.daemons.httpsProxy = {
    serviceConfig = {
      # macOS 26+ SIP blocks unsigned Nix store binaries for system daemons
      # with non-root UserName (EX_CONFIG 78). /bin/sh is Apple-signed and
      # ref: macos-service-hardening.instructions.md -- SIP /bin/sh wrapper
      # Upstream <https://github.com/nix-darwin/nix-darwin/issues/1219> tracks
      # making launchd services show descriptive names; do not revisit until
      # that issue is resolved.
      ProgramArguments = [
        "/bin/sh"
        "-c"
        "exec ${nucleusApps.nucleus}/bin/nucleus svc daemon caddy '${caddyfile}'"
      ];
      KeepAlive = true;
      RunAtLoad = true;
      UserName = username;
      EnvironmentVariables = daemonEnv;
      StandardOutPath = "${systemLogDir}/caddy/stdout.log";
      StandardErrorPath = "${systemLogDir}/caddy/stderr.log";
    };
  };
}
