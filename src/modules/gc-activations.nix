# Shared nucleus GC entry points (cross-host).
#
# Log rotation, Nix store collection, and the weekly sweep are the same three
# python commands on every host; only the systemd and launchd wrappers differ.
# Both platform layers import this module instead of naming a script.
{ nucleusApps }:
{
  logGcSystem = "${nucleusApps.nucleus-logs}/bin/nucleus-logs gc --scope system";

  logGcUser = "${nucleusApps.nucleus-logs}/bin/nucleus-logs gc --scope user";

  nixStoreGc = "${nucleusApps.nucleus-gc}/bin/nucleus-gc nix-store";

  gcWeekly = "${nucleusApps.nucleus-gc}/bin/nucleus-gc";
}
