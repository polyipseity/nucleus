# Size string parsing shared by VM provisioning. src/nucleus_windows/size.py and
# src/nucleus_vm/sizes.py implement the IDENTICAL grammar; keep them in sync
# (see test_size_grammar_parity_across_implementations in
# tests/modules/vm-setup-manifest-tests.nix).
#
# Grammar: ^([0-9]+) ?(kB|MB|GB|TB|kiB|MiB|GiB|TiB)$
#   - Decimal prefixes (kB/MB/GB/TB) multiply by powers of 10.
#   - Binary prefixes (kiB/MiB/GiB/TiB) multiply by powers of 2.
#   - One optional space between number and prefix is allowed.
#   - Case-sensitive: KB, KiB and lowercase prefixes are invalid.
# Invalid strings abort evaluation rather than coercing to a value.
let
  factors = {
    kB = 1000;
    MB = 1000000;
    GB = 1000000000;
    TB = 1000000000000;
    kiB = 1024;
    MiB = 1024 * 1024;
    GiB = 1024 * 1024 * 1024;
    TiB = 1024 * 1024 * 1024 * 1024;
  };
  grammar = "^([0-9]+) ?(kB|MB|GB|TB|kiB|MiB|GiB|TiB)$";
in
{
  # Exact byte count, or an evaluation error when invalid.
  parse =
    input:
    let
      m = builtins.match grammar input;
    in
    if m == null then
      builtins.throw "invalid size string '${input}' (expected ${grammar})"
    else
      builtins.fromJSON (builtins.elemAt m 0) * factors.${builtins.elemAt m 1};

  # Rounds UP to whole MiB so guest memory never under-allocates the declared
  # size (UTM and the QEMU -m flag take MiB).
  ceilMib = bytes: (bytes + 1048576 - 1) / 1048576;
}
