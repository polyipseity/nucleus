# Vagrant plugin registration under the managed VAGRANT_HOME.
#
# The provider gems come from the store through the wrapper built in
# src/nucleus_vm/vagrant-plugins.nix. Vagrant still needs a registry entry per plugin in
# $VAGRANT_HOME/plugins.json, which this module writes and then verifies, so a
# plugin that fails to load surfaces as a failed activation instead of a
# missing provider much later.
{
  hostName,
  lib,
  nucleusApps,
  pkgs,
  username,
  ...
}:
let
  plugins = import ./vagrant-plugins.nix { inherit lib pkgs; };

  vagrantHome =
    (import ../nucleus/config/env-secrets.nix {
      inherit
        lib
        pkgs
        username
        hostName
        ;
    }).resolveValue
      "VAGRANT_HOME"
      hostName;
in
{
  # WHY after linkGeneration: the wrapper is linked by then, so the check runs
  # the same `vagrant` the user gets.
  home.activation.installVagrantPlugins = lib.hm.dag.entryAfter [ "linkGeneration" ] ''
    "${nucleusApps.nucleus}/bin/nucleus" packages install-vagrant-plugins \
      "${plugins.package}/bin/vagrant" \
      "${pkgs.jq}/bin/jq" \
      "${pkgs.gawk}/bin/awk" \
      "${pkgs.coreutils}/bin/tr" \
      "${vagrantHome}" \
      '${builtins.toJSON plugins.registry}'
  '';
}
