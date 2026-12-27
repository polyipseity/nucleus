# Shared Nix space thresholds derived from src/nucleus/space-policy.json.
let
  policy = builtins.fromJSON (builtins.readFile ../../space-policy.json);
in
{
  inherit policy;
  mkNixSpacePolicy = policy: {
    max-free = policy.maxFreeBytes;
    min-free = policy.minFreeBytes;
  };
}
