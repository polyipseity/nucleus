# WHY pythonModules is a parameter: a Python command imports its
# packages from $out/src, so only the app whose wrapper runs Python passes
# them. Keeping them out of the default tree leaves it keyed on the script
# directory alone, so a change under src/nucleus* rebuilds the nucleus binary
# instead of every activation bundle.
#
# WHY no separate platform or host tree copy: the readers of this tree are
# the nucleus binary wrapper, which imports its Python packages from $out/src
# and walks to src/scripts/notify, activation blocks that run a bundled Python
# package (nucleus_macos, nucleus_nixos) or a src/scripts/ payload file, and
# home.file entries that symlink src/scripts/ shims into ~/.local/bin. Platform
# and host modules ship inside their nucleus_* packages and are read from the
# live checkout by the module that needs them, so a separate store copy has no
# reader.
{
  pkgs,
  pythonModules ? [ ],
}:

let
  inherit (pkgs) lib;

  bashShebang = import ./bash-shebang.nix { inherit pkgs; };

  # No trailing slash, so concatenating a child name stays a valid path.
  srcRoot = ../..;
in
pkgs.runCommand "nucleus-script-tree"
  {
    preferLocalBuild = true;
  }
  ''
    mkdir -p "$out/src"
    cp -r "${../../scripts}" "$out/src/scripts"
    # Python packages sit beside the script tree so a command's `__file__` walk
    # reaches src/scripts/notify from the store, exactly as it reaches it from
    # a checkout. Path concatenation, not interpolation, so the whole src/ tree
    # never enters the store as a source.
    ${lib.concatMapStrings (name: ''
      cp -r "${srcRoot + "/${name}"}" "$out/src/${name}"
    '') pythonModules}
    chmod -R +x "$out"
    chmod -R u+w "$out"
    ${bashShebang.rewriteBashShebang "$out/src"}
    chmod -R +x "$out"
  ''
