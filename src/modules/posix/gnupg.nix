# Shared GnuPG runtime settings for non-Home-Manager hosts.
{
  lib,
  nucleusApps,
  pkgs,
  options,
  ...
}:
lib.mkIf
  (
    pkgs.stdenv.hostPlatform.isDarwin
    && options ? programs
    && options.programs ? gnupg
    && options.programs.gnupg ? agent
  )
  {
    # Keep the nix-darwin GnuPG agent enabled so the runtime daemon follows the
    # same derivation line as the CLI tools installed from pkgs.
    programs.gnupg.agent = {
      enable = true;
      enableSSHSupport = true;
    };

    # Write gpg-agent.conf via activation script because nix-darwin at the
    # pinned revision (a1fa429) does not expose programs.gnupg.agent.settings.
    # Without this file, pinentry-program defaults to the first on PATH and
    # allow-loopback-pinentry is unset, breaking non-interactive signing.
    # Fragment from src/modules/posix/gnupg.nix
    system.activationScripts.postActivation.text = lib.mkAfter ''
      "${nucleusApps.nucleus-utils}/bin/nucleus-utils" secrets configure-gpg-agent \
        --pinentry "${pkgs.pinentry_mac}/bin/pinentry-mac"
    '';
  }
