{
  lib,
  rustPlatform,
  fetchFromGitHub,
  git,
}:
rustPlatform.buildRustPackage rec {
  pname = "rv";
  version = "0.24.0";
  src = fetchFromGitHub {
    owner = "A2-ai";
    repo = "rv";
    rev = "v${version}";
    hash = "sha256-DUePHNymg7xAjSYRVmN3X9mpewjm1qdT9fYRjNUTh34=";
  };
  # WHY: upstream declares the rv binary behind the cli feature; self-update is
  # left off because a Nix store binary must not replace itself.
  buildFeatures = [ "cli" ];
  # WHY: nixpkgs-next cargo hooks force system AWS-LC, while rv's locked
  # aws-lc-sys builds from its vendored source without a system AWS-LC
  # dependency.
  dontCargoUseSystemLibs = true;
  # WHY: unit tests invoke git; integration tests require network or an R
  # installation unavailable in the build sandbox.
  nativeCheckInputs = [ git ];
  cargoTestFlags = [ "--lib" ];
  cargoHash = "sha256-9NCspW7C2r/Q9QA9GjX06Ztd0MZrmn4IDykeqQ2x0Nc=";
  meta = with lib; {
    description = "Declarative R package manager";
    homepage = "https://github.com/A2-ai/rv";
    license = licenses.mit;
    mainProgram = "rv";
  };
}
