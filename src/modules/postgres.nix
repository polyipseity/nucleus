# General-purpose loopback PostgreSQL service for all hosts.
#
# PostgreSQL server for macOS and NixOS; Windows provisions the native twin in
# src/platforms/Windows/modules/system/Sync-PostgresService.ps1.
#
# The endpoint (host/port) comes from the centralized service registry
# (src/modules/services.json). Passwords are exposed to consumers as
# POSTGRES_PASSWORD by the shared env catalog
# (src/modules/env/env-secrets.json).
{
  config,
  lib,
  options,
  pkgs,
  username,
  ...
}:
let
  servicesJSON = builtins.fromJSON (builtins.readFile ./services.json);
  postgresCfg = servicesJSON.postgres.network.default;

  hasLaunchdDaemonsOption = options ? launchd && options.launchd ? daemons;
  # WHY platform-gate: nix-darwin exposes a services.postgresql option, so an
  # option-presence check alone would fire both the launchd daemon and the
  # nix-darwin module on macOS. The services.postgresql branch is gated with
  # lib.mkIf pkgs.stdenv.isLinux so the launchd wrapper stays the sole macOS
  # path.
  hasPostgresqlOption = options ? services && options.services ? postgresql;
in
{
  config = lib.mkMerge [
    # nix-darwin has no services.postgresql module, so run postgres via launchd.
    (lib.optionalAttrs hasLaunchdDaemonsOption {
      launchd.daemons."postgres" = {
        serviceConfig = {
          Label = "local.postgres";
          # macOS 26+ SIP blocks unsigned store binaries for system daemons with
          # non-root UserName (EX_CONFIG 78); /bin/sh is Apple-signed.
          # ref: macos-service-hardening.instructions.md -- SIP /bin/sh wrapper
          ProgramArguments = [
            "/bin/sh"
            "-c"
            ''
              _data_dir="/Library/Application Support/nucleus/postgres"
              _socket_dir="$_data_dir"
              mkdir -p "$_data_dir"
              chmod 0700 "$_data_dir"

              if [ ! -f "$_data_dir/PG_VERSION" ]; then
                ${pkgs.postgresql_18}/bin/initdb \
                  -D "$_data_dir" \
                  --username=${username} \
                  --auth-local=trust \
                  --auth-host=scram-sha-256 \
                  --encoding=UTF8 \
                  --locale=C \
                  --no-instructions
              fi

              (
                _ticks=60
                while [ "$_ticks" -gt 0 ]; do
                  if ${pkgs.postgresql_18}/bin/pg_isready \
                    -h "$_socket_dir" \
                    -p ${toString postgresCfg.port} \
                    -q 2>/dev/null; then
                    break
                  fi
                  sleep 1
                  _ticks=$((_ticks - 1))
                done
                ${pkgs.postgresql_18}/bin/psql \
                  -h "$_socket_dir" \
                  -p ${toString postgresCfg.port} \
                  -U ${username} \
                  -d postgres \
                  -v ON_ERROR_STOP=1 <<'SQL'
              SELECT 'CREATE ROLE litellm LOGIN' WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'litellm')\gexec
              SELECT 'CREATE DATABASE litellm OWNER litellm' WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = 'litellm')\gexec
              ALTER DATABASE litellm OWNER TO litellm;
              SQL
              ) &

              exec ${pkgs.postgresql_18}/bin/postgres \
                -D "$_data_dir" \
                -c listen_addresses=${postgresCfg.host} \
                -c port=${toString postgresCfg.port} \
                -c unix_socket_directories="$_socket_dir"
            ''
          ];
          KeepAlive = true;
          RunAtLoad = true;
          UserName = username;
          StandardOutPath = "${config.nucleus.logging.systemLogDir}/postgres/stdout.log";
          StandardErrorPath = "${config.nucleus.logging.systemLogDir}/postgres/stderr.log";
        };
      };
    })

    # NixOS: native postgresql module (Linux only; nix-darwin uses launchd).
    (lib.optionalAttrs hasPostgresqlOption (
      lib.mkIf pkgs.stdenv.isLinux {
        services.postgresql = {
          enable = true;
          package = pkgs.postgresql_18;
          enableTCPIP = true;
          settings = {
            listen_addresses = lib.mkForce postgresCfg.host;
            port = postgresCfg.port;
          };
          ensureDatabases = [ "litellm" ];
          ensureUsers = [
            {
              name = "litellm";
              ensureDBOwnership = true;
            }
          ];
        };

        # Password sync is deferred until env_postgres_password exists in the SOPS
        # catalog and src/secrets/system.yml. The role is created passwordless for
        # local peer/trust bootstrap; a follow-up task wires the secret.
      }
    ))
  ];
}
