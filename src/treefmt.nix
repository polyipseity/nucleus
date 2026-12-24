# src/treefmt.nix - treefmt configuration, imported by flake.nix via mkWrapper.

{ pkgs, ... }:
{
  projectRootFile = "src/flake.nix";

  programs = {
    nixfmt.enable = true;
    deadnix.enable = true;
    yamllint.enable = true;
    shellcheck = {
      enable = true;
      # SCRIPTDIR resolves `# shellcheck source=` relative to each script dir,
      # and external-sources follows the sourced files it needs.
      source-path = "SCRIPTDIR";
      external-sources = true;
      # Lowest severity, so every finding fails the build.
      severity = "style";
    };

    shfmt = {
      enable = true;
      useEditorConfig = true;
    };
    taplo.enable = true;
    packer.enable = true;
    actionlint.enable = true;
    pinact = {
      enable = true;
      update = false; # WHY: pre-commit must not hit GitHub API or bump action versions
      verify = false; # WHY: offline check uses --no-api instead of --verify
    };
    zizmor.enable = true;

    # WHY hand-wired: treefmt-nix at this rev ships no rumdl module (only mdformat,
    # mdsh, prettier). mdformat stays disabled because it fights the authoring policy
    # against hard-wrap reflow; rumdl formats and lints with the rules in
    # src/users/default/rumdl/rumdl.toml.
    # WHY formatter, not a check step: bare treefmt in check step 01 writes changes in
    # place, and `treefmt --fail-on-change` (`nucleus check sh`) only detects them. Do not
    # replace this with a hand-rolled `rumdl check` step in check step 01: treefmt
    # already owns the formatter contract, and a bespoke step would duplicate it.
    mdformat.enable = false;
    # WHY: high false-positive rate on domain terms, secrets blobs, and vendored symbol lists
    typos.enable = false;
  };

  settings.formatter.pinact.options = [
    "--fix=false"
    "--no-api"
  ];

  settings.formatter.rumdl = {
    command = "${pkgs.rumdl}/bin/rumdl";
    options = [ "fmt" ];
    includes = [
      "*.md"
      "*.mdoc"
      "*.mdown"
      "*.mdx"
      "*.mkd"
      "*.mkdn"
      "*.markdown"
      "*.rmd"
    ];
  };

  settings.excludes = [
    # discord-music-rpc app writes its config only when the schema needs
    # migration (diff-driven, stat-cached), so treefmt should not touch the
    # managed file; it only manages files that the project owns exclusively.
    "src/users/*/discord-music-rpc/config.yml"
    # WHY: Hermes rewrites both config.yaml symlink targets on every save
    # (hermes_cli/config.py save_config, strip_defaults=True), so the repo does
    # not own their formatting; linting them here would fail on Hermes' own dump.
    "src/users/*/hermes/config.yml"
    "src/users/*/hermes/profiles/gateway/config.yml"
    # WHY: the managed rumdl config is byte-pinned by the owner's block, and
    # taplo rewrites its eight-extension array onto multiple lines.
    "src/users/default/rumdl/rumdl.toml"
    "vendor/**"
  ];
}
