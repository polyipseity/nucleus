"""The declarative grammar of ``nucleus packages``."""

from nucleus.core.cli import (
    CommandSpec,
    Option,
    Parsed,
    Positional,
    Subcommand,
    UsageError,
    render_usage,
)

"""Public API of this module."""
__all__ = ("COMMAND_SPEC", "optional_value", "usage_error")

"The summaries of the managed-package verbs, keyed by token."
_SUMMARIES = (
    (
        "init-rustup",
        "Clear the default rustup toolchain and install the locked channels.",
    ),
    ("install-bun-packages", "Converge the declared global Bun packages."),
    (
        "install-cargo-binstall-packages",
        "Converge the managed cargo-binstall crate set.",
    ),
    ("install-pi-packages", "Converge the declared Pi packages."),
    (
        "install-pwsh-module",
        "Install a PowerShell module at its lockfile-pinned version.",
    ),
    ("install-uv-tools", "Converge the managed uv tool set."),
    (
        "install-vagrant-plugins",
        "Write and verify the managed Vagrant provider registry.",
    ),
    ("sync-rv", "Sync the rv project package lock."),
    ("update-nix-index", "Refresh the pinned prebuilt nix-index database."),
    ("verify-archiving-stack", "Verify the 7z CLI and macOS Keka registration."),
)


def _positional(name: str, help_text: str, *, required: bool = True) -> Positional:
    """Return one declared positional argument."""
    return Positional(name=name, help=help_text, required=required)


"""The declarative grammar of ``nucleus packages``."""
COMMAND_SPEC = CommandSpec(
    name="packages",
    summary="Converge managed developer toolchains and package sets.",
    description="Converge the managed developer toolchains and package sets.",
    options=(
        Option(
            long="--help",
            short="-h",
            dest="help",
            takes_value=False,
            help="Show help.",
        ),
    ),
    subcommands=(
        Subcommand(
            name="init-rustup",
            summary=_SUMMARIES[0][1],
            handler="init-rustup",
            positionals=(
                _positional("rustup", "Rustup executable."),
                _positional("jq", "JQ executable (unused).", required=False),
            ),
        ),
        Subcommand(
            name="install-bun-packages",
            summary=_SUMMARIES[1][1],
            handler="install-bun-packages",
            positionals=(
                _positional("jq", "JQ executable (unused)."),
                _positional("bun", "Bun executable."),
                _positional("awk", "AWK executable (unused)."),
                _positional("node-gyp", "node-gyp executable."),
                _positional("python3", "Python interpreter for node-gyp."),
                _positional("make", "Make executable for node-gyp."),
                _positional("desired-json", "Desired package JSON."),
            ),
        ),
        Subcommand(
            name="install-cargo-binstall-packages",
            summary=_SUMMARIES[2][1],
            handler="install-cargo-binstall-packages",
            positionals=(
                _positional("jq", "JQ executable (unused)."),
                _positional("awk", "AWK executable (unused)."),
                _positional("desired-json", "Desired crate JSON."),
                _positional("cargo", "Cargo executable."),
                _positional("cargo-binstall", "Cargo-binstall executable."),
                _positional("sccache", "Sccache wrapper (optional).", required=False),
            ),
        ),
        Subcommand(
            name="install-pi-packages",
            summary=_SUMMARIES[3][1],
            handler="install-pi-packages",
            positionals=(
                _positional("jq", "JQ executable (unused)."),
                _positional("pi", "Pi executable."),
                _positional("awk", "AWK executable (unused)."),
                _positional("sed", "Sed executable."),
                _positional("desired-json", "Desired package JSON."),
                _positional("bun-bin-dir", "Directory containing the Bun executable."),
            ),
        ),
        Subcommand(
            name="install-pwsh-module",
            summary=_SUMMARIES[4][1],
            handler="install-pwsh-module",
            positionals=(
                _positional("pwsh", "PowerShell executable."),
                _positional("module", "Module name."),
                _positional("version", "Lockfile-pinned module version."),
                _positional(
                    "privilege-command", "Privilege command (optional).", required=False
                ),
            ),
        ),
        Subcommand(
            name="install-uv-tools",
            summary=_SUMMARIES[5][1],
            handler="install-uv-tools",
            positionals=(
                _positional("uv", "UV executable."),
                _positional("awk", "AWK executable (unused)."),
                _positional("grep", "Grep executable (unused)."),
                _positional("jq", "JQ executable (unused)."),
                _positional("desired-json", "Desired tool JSON."),
            ),
        ),
        Subcommand(
            name="install-vagrant-plugins",
            summary=_SUMMARIES[6][1],
            handler="install-vagrant-plugins",
            positionals=(
                _positional("vagrant", "Vagrant executable."),
                _positional("jq", "JQ executable (unused)."),
                _positional("gawk", "Gawk executable (unused)."),
                _positional("tr", "Tr executable (unused)."),
                _positional("vagrant-home", "Vagrant home directory."),
                _positional("registry-json", "Vagrant provider registry JSON."),
            ),
        ),
        Subcommand(
            name="sync-rv",
            summary=_SUMMARIES[7][1],
            handler="sync-rv",
            positionals=(_positional("repo-root", "Repository root."),),
        ),
        Subcommand(
            name="update-nix-index",
            summary=_SUMMARIES[8][1],
            handler="update-nix-index",
            positionals=(
                _positional("model-dir", "Model directory.", required=False),
                _positional("sha256sum", "SHA-256 tool.", required=False),
                _positional("jq", "JQ executable (unused).", required=False),
                _positional("lockfile", "Lockfile path.", required=False),
            ),
        ),
        Subcommand(
            name="verify-archiving-stack",
            summary=_SUMMARIES[9][1],
            handler="verify-archiving-stack",
            positionals=(_positional("7z", "7z executable."),),
        ),
    ),
)


def usage_error(parsed: Parsed, message: str) -> UsageError:
    """Build a usage error for ``parsed`` using the shared renderer."""
    return UsageError(message, render_usage(COMMAND_SPEC, command=parsed.command))


def optional_value(parsed: Parsed, dest: str) -> str:
    """Return an optional positional string or an empty string when absent."""
    raw = parsed.values.get(dest)
    if raw is None:
        return ""
    if isinstance(raw, str):
        return raw
    raise TypeError(f"positional '{dest}' is not a scalar string value")
