"""Managed developer-toolchain convergence, ported from ``src/scripts/packages``.

Each verb keeps the positional-argument contract of the shell file it replaced,
because Nix activation passes those arguments positionally and a reordered argv
would converge the wrong tools. A verb returns the step's exit status and reports
its own failures through :mod:`nucleus_packages.console`.
"""

from collections.abc import Callable, Mapping, Sequence
from types import MappingProxyType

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


def main(argv: Sequence[str]) -> int:
    """Dispatch one managed-package verb and return its exit code.

    An unknown or missing verb is a usage error and exits 2, so a mistyped store
    path fails loudly instead of converging nothing.
    """
    try:
        if not argv or argv[0] not in _VERBS:
            console.error_line(f"usage: nucleus-packages {{{'|'.join(_VERBS)}}}")
            return 2
        return _VERBS[argv[0]](argv[1:])
    except console.PackagesError as failure:
        if not failure.reported:
            console.error_line(str(failure))
        return failure.code
