# WHY pythonModules is a parameter: a Python command imports its
# packages from $out/src, so only the app whose wrapper runs Python passes
# them. Keeping them out of the default tree leaves it keyed on the script
# directory alone, so a change under src/nucleus* rebuilds the nucleus binary
# instead of every activation bundle.
#
# WHY no platforms/ or hosts/*/scripts copy: the only readers of this tree are
# a launcher importing its Python package and an activation fragment running
# src/scripts/<path>.sh. Both host trees are compiled from the live checkout by
# the module that needs them, so a store copy of either has no reader.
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
