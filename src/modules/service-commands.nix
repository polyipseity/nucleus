# Shared nucleus service entry points (cross-host).
#
# The payloads are the same Python commands on every host; only the launchd
# and systemd wrappers differ. Each entry is an argv so a launchd
# ProgramArguments array and a systemd command line parse it identically.
{ nucleusApps }:
{
  camilladspHeartbeat = [
    "${nucleusApps.nucleus-svc}/bin/nucleus-svc"
    "daemon"
    "camilladsp-heartbeat"
  ];

  camilladspRun = [
    "${nucleusApps.nucleus-svc}/bin/nucleus-svc"
    "daemon"
    "camilladsp-run"
  ];

  hermesBackup = [
    "${nucleusApps.nucleus-utils}/bin/nucleus-utils"
    "hermes-backup"
  ];

  litellmDaemon = [
    "${nucleusApps.nucleus-svc}/bin/nucleus-svc"
    "daemon"
    "litellm-daemon"
  ];

  rcloneMount = [
    "${nucleusApps.nucleus-svc}/bin/nucleus-svc"
    "daemon"
    "rclone-mount"
  ];
}
