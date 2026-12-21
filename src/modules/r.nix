# Managed R environment for POSIX hosts.
#
# WHY: a single wrapped R keeps the package set explicit and lets core/default.nix
# expose it as one managed package. The list is the T16 owner-confirmed
# baseline (2026-12-03); changes go through the same size/confirmation gate.
#
# WHY: texlive arrives through nixpkgs' R derivation (its buildInputs include
# texlive-2025-final-env), not through this module. R's manual and tex checks
# depend on it; upstream intends this and it is not stripped here.
{ pkgs }:
let
  rPackages = with pkgs.rPackages; [
    DBI
    RSQLite
    broom
    data_table
    duckdb
    glmnet
    httr2
    jsonlite
    knitr
    lme4
    lubridate
    quarto
    rmarkdown
    survival
    tidymodels
    tidyverse
    xml2
  ];
in
{
  R = pkgs.rWrapper.override {
    packages = rPackages;
  };
  radian = pkgs.radianWrapper.override {
    packages = rPackages;
  };
}
