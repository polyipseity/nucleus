"""Managed developer-toolchain convergence, ported from ``src/scripts/packages``.

Each verb keeps the positional-argument contract of the shell file it replaced,
because Nix activation passes those arguments positionally and a reordered argv
would converge the wrong tools. A verb returns the step's exit status and reports
its own failures through :mod:`nucleus_packages.console`.
"""

import sys
from collections.abc import Callable, Mapping, Sequence
from types import MappingProxyType

from nucleus import Invocation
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

"""Public API of this module."""
__all__ = ("main",)

"""How one verb receives the arguments that follow its name."""
type Verb = Callable[[Sequence[str]], int]

"""The verbs, keyed by the token a caller writes."""
_VERBS: Mapping[str, Verb] = MappingProxyType(
    {
        "init-rustup": rustup.run,
        "install-bun-packages": bun.run,
        "install-cargo-binstall-packages": cargo_binstall.run,
        "install-pi-packages": pi.run,
        "install-pwsh-module": pwsh_module.run,
        "install-uv-tools": uv_tools.run,
        "install-vagrant-plugins": vagrant_plugins.run,
        "sync-rv": rv.run,
        "update-nix-index": nix_index.run,
        "verify-archiving-stack": archiving.run,
    }
)

"""The single usage line, its verb list taken from :data:`_VERBS` order."""
_USAGE = f"usage: nucleus packages [-h|--help] {{{'|'.join(_VERBS)}}}"


def main(invocation: Invocation) -> int:
    """Dispatch one managed-package verb and return its exit code.

    ``-h`` and ``--help`` print the usage line on stdout and exit 0. An unknown
    or missing verb is a usage error and exits 2, so a mistyped store path fails
    loudly instead of converging nothing.
    """
    try:
        arguments = invocation.args
        if arguments and arguments[0] in ("-h", "--help"):
            sys.stdout.write(f"{_USAGE}\n")
            return 0
        if not arguments or arguments[0] not in _VERBS:
            console.error_line(_USAGE)
            return 2
        return _VERBS[arguments[0]](arguments[1:])
    except console.PackagesError as failure:
        if not failure.reported:
            console.error_line(str(failure))
        return failure.code
