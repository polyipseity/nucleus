# src/modules/lib/scripts-bundle.nix: single derivation bundling the repo-root
# scripts/ directory at $out/scripts/. writeNucleusShellApplication symlinks it
# into every app as $out/scripts, and the app layout suite asserts that link, so
# the directory stays until the wrapper drops it.
#
# Also symlinks script-tree's src/ as $out/src so scripts that source
# ../src/scripts/lib/* still work when SCRIPT_DIR resolves inside scripts-bundle
# (physical path through the scripts/ symlink).
{ pkgs, scriptTree }:

let
  bashShebang = import ./bash-shebang.nix { inherit pkgs; };
in
pkgs.runCommand "nucleus-scripts-bundle"
  {
    preferLocalBuild = true;
  }
  ''
    mkdir -p "$out"
    cp -r "${../../../scripts}" "$out/scripts"
    chmod -R +x "$out/scripts"
    chmod -R u+w "$out/scripts"
    ${bashShebang.rewriteBashShebang "$out/scripts"}
    chmod -R +x "$out/scripts"
    ln -s ${scriptTree}/src "$out/src"
  ''
