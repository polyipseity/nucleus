# Managed R environment for POSIX hosts.
#
# WHY: a single wrapped R keeps the package set explicit and lets core.nix
# expose it as one managed package. The list is the T16 owner-confirmed
# baseline (2026-12-03); changes go through the same size/confirmation gate.
{ pkgs }:
pkgs.rWrapper.override {
  packages = with pkgs.rPackages; [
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
}
