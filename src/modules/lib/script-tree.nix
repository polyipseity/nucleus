# WHY pythonPackages is a parameter: a ported Python command imports its
# packages from $out/src, so only the app whose wrapper runs Python passes
# them. Keeping them out of the default tree leaves it keyed on the script
# directories alone, so a change under src/nucleus* rebuilds one app instead
# of every activation bundle.
{
  pkgs,
  pythonPackages ? [ ],
}:

let
  inherit (pkgs) lib;

  # Eval-time discovery: a new host scripts/ dir needs no edit here, and only
  # directories that exist are interpolated.
  hostScriptTrees =
    map
      (host: {
        inherit host;
        scripts = ../../hosts + "/${host}/scripts";
      })
      (
        lib.filter (host: builtins.pathExists (../../hosts + "/${host}/scripts")) (
          builtins.attrNames (builtins.readDir ../../hosts)
        )
      );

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
    cp -r "${../../platforms}" "$out/src/platforms"
    # Python packages sit beside the script tree so a command's `__file__` walk
    # reaches src/scripts/notify from the store, exactly as it reaches it from
    # a checkout. Path concatenation, not interpolation, so the whole src/ tree
    # never enters the store as a source.
    ${lib.concatMapStrings (name: ''
      cp -r "${srcRoot + "/${name}"}" "$out/src/${name}"
    '') pythonPackages}
    ${lib.concatMapStrings (entry: ''
      mkdir -p "$out/src/hosts/${entry.host}"
      cp -r "${entry.scripts}" "$out/src/hosts/${entry.host}/scripts"
    '') hostScriptTrees}
    chmod -R +x "$out"
    chmod -R u+w "$out"
    ${bashShebang.rewriteBashShebang "$out/src"}
    chmod -R +x "$out"
  ''
