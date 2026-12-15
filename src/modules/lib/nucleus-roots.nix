# Nucleus consolidated root paths.
#
# At most two native roots per host, plus a ~/.nucleus hub per user. Code
# references only root paths, never the physical conventional locations they
# point at.
#
#   macOS:   USER  ~/Library/Application Support/nucleus
#            SYSTEM /Library/Application Support/nucleus
#   NixOS:   USER  ~/.local/share/nucleus
#            SYSTEM /var/lib/nucleus
#
# Pure function, not a module: call with `pkgs`.
{ pkgs }:
let
  isDarwin = pkgs.stdenv.hostPlatform.isDarwin;

  nucleusUserRootFor =
    userHome:
    if isDarwin then
      "${userHome}/Library/Application Support/nucleus"
    else
      "${userHome}/.local/share/nucleus";

  nucleusSystemRoot = if isDarwin then "/Library/Application Support/nucleus" else "/var/lib/nucleus";

  nucleusHubDirFor = userHome: "${userHome}/.nucleus";

  # Physical user link targets: the canonical directories that root symlinks
  # point at for the current host platform. Single source of truth used by
  # activation setup and sandbox write grants.
  userLinkTargetsFor =
    userHome:
    if isDarwin then
      {
        logs = "${userHome}/Library/Logs/nucleus";
        state = "${userHome}/Library/State/nucleus";
      }
    else
      {
        logs = "${userHome}/.local/state/nucleus/log";
      };
in
{
  inherit
    nucleusUserRootFor
    nucleusSystemRoot
    nucleusHubDirFor
    userLinkTargetsFor
    ;
}
