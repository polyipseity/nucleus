# Shared nucleus GC entry points (cross-host).
#
# The two log-rotation commands, Nix store collection, and the weekly sweep are
# the same four nucleus commands on every host; only the systemd and launchd
# wrappers differ.
# Both platform layers import this module instead of naming a script. The
# weekly sweep disables the steps owned by the daily jobs so one scheduler owns
# each GC slice.
{ nucleusApps }:
{
  logGcSystem = "${nucleusApps.nucleus}/bin/nucleus logs gc --scope system";

  logGcUser = "${nucleusApps.nucleus}/bin/nucleus logs gc --scope user";

  nixStoreGc = "${nucleusApps.nucleus}/bin/nucleus gc nix-store";

  gcWeekly = "${nucleusApps.nucleus}/bin/nucleus gc --no-system-gc --no-nix-gc --no-log-gc --no-sccache-gc";
}
