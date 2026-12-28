# Shared Home Manager activation hook for the USER-scope service health store.
#
# Runs before setupLaunchAgents so records written by newly started agents
# survive the reset, and before linkGeneration so the reset is ordered ahead of
# the first package links.
{
  lib,
  nucleusApps,
  ...
}:
{
  home.activation.resetServiceHealth =
    lib.hm.dag.entryBetween [ "setupLaunchAgents" ] [ "linkGeneration" ]
      ''
        NUCLEUS_NONINTERACTIVE=1 "${nucleusApps.nucleus}/bin/nucleus" svc reset-health --user
      '';
}
