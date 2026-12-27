"""Managed developer-toolchain convergence.

Each verb reads its positional arguments from the shared ``CommandSpec`` parser
and returns the step's exit status. Failures are reported through
:mod:`nucleus_packages.console`, while caller mistakes use the shared usage error
path and exit status 2.
"""

from collections.abc import Callable, Mapping, Sequence
from types import MappingProxyType

from nucleus import Invocation
from nucleus.core import cli as core_cli
from nucleus.core import process, stream
from nucleus.core.cli import Parsed
from nucleus_packages import (
    archiving,
    bun,
    cargo_binstall,
    console,
    nix_index,
    pi,
    pwsh_module,
    rustup,
    rv,
    uv_tools,
    vagrant_plugins,
)
from nucleus_packages.spec import COMMAND_SPEC, usage_error

"""Public API of this module."""
__all__ = ("COMMAND_SPEC", "main")

"""How one verb receives the parsed arguments after its name."""
type Verb = Callable[[Parsed], int]

"""The stage the packages CLI streams a PowerShell module install under."""
_PWSH_MODULE_STAGE = "install-pwsh-module"


def _pwsh_module_verb(parsed: Parsed) -> int:
    """Run the pwsh module verb with an explicit live runner for the CLI."""
    report = stream.Report.for_command(
        (_PWSH_MODULE_STAGE,), (_PWSH_MODULE_STAGE,), None
    )

    def run(
        argv: Sequence[str],
        *,
        display: stream.Display,
        label: str,
        check: bool = False,
    ) -> process.Completed:
        """Run one installer child live under the bound report and stage."""
        return stream.run(
            argv,
            display=display,
            label=label,
            check=check,
            stage=_PWSH_MODULE_STAGE,
            report=report,
        )

    return pwsh_module.run(parsed, run=run)


"""The verbs, keyed by the token a caller writes."""
_VERBS: Mapping[str, Verb] = MappingProxyType(
    {
        "init-rustup": rustup.run,
        "install-bun-packages": bun.run,
        "install-cargo-binstall-packages": cargo_binstall.run,
        "install-pi-packages": pi.run,
        "install-pwsh-module": _pwsh_module_verb,
        "install-uv-tools": uv_tools.run,
        "install-vagrant-plugins": vagrant_plugins.run,
        "sync-rv": rv.run,
        "update-nix-index": nix_index.run,
        "verify-archiving-stack": archiving.run,
    }
)


def main(invocation: Invocation) -> int:
    """Dispatch one managed-package verb and return its exit code.

    ``-h`` and ``--help`` print help on stdout and exit 0. An unknown verb or
    malformed arguments are usage errors and exit 2, so a mistyped store path
    fails loudly instead of converging nothing.
    """
    try:
        try:
            parsed = core_cli.parse_invocation(COMMAND_SPEC, invocation)
        except core_cli.UsageError as error:
            return core_cli.fail_usage(COMMAND_SPEC, error)
        if parsed.help:
            return core_cli.write_help(COMMAND_SPEC, parsed.command)
        try:
            return _run(parsed)
        except core_cli.UsageError as error:
            return core_cli.fail_usage(COMMAND_SPEC, error)
    except console.PackagesError as failure:
        if not failure.reported:
            console.error_line(str(failure))
        return failure.code


def _run(parsed: Parsed) -> int:
    """Run the selected verb with its parsed values."""
    if len(parsed.command) != 1:
        raise usage_error(parsed, "missing action (managed-package verb)")
    return _VERBS[parsed.command[0]](parsed)
