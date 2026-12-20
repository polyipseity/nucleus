"""The usage text ``nucleus update`` prints.

The usage text is a literal; ``--help`` writes it on stdout, and a caller mistake
repeats it on stderr.
"""

import sys

"""Public API of this module."""
__all__ = ("LOCKFILE_TEXT", "TEXT", "write_lockfile", "write_update")

"""The ``update`` command usage text."""
TEXT = """usage: nucleus update update|lockfile [options]
  -h|--help                 Show usage.
  update    Update flake inputs and rewrap SOPS-managed files (default).
  lockfile  Query each available tool for the current version of each pinned
            item and write an updated lockfile atomically.

  update options:
    --flake|--no-flake    Control nix flake update (default: --flake).
    --sops|--no-sops      Control sops updatekeys (default: --sops).
    --force               Bypass the 14-day nixpkgs age guard.

  lockfile options:
    --sections <list>     Comma-separated section names to update (default: all).
    --verify              Check for updates without writing (exit 1 if changes).
    --verify-installed    Verify installed tool versions against the pinned
                          lockfile sections (exit 1 on drift; never writes).
    --list-sections       Print valid section names, one per line.
"""

"""The ``lockfile`` subcommand usage text."""
LOCKFILE_TEXT = """usage: nucleus update lockfile [--sections <comma-separated>] [--verify] [--verify-installed] [--list-sections]
  Query each available tool for the current version of each pinned item (the WinGet section derives versions from microsoft/winget-pkgs and adds missing keys) and write an updated lockfile atomically.

Options:
  --sections <list>  Comma-separated section names to update (default: all)
  --verify           Check for updates without writing (exit 1 if changes would be made)
  --verify-installed  Verify installed tool versions against the pinned lockfile
                      sections (exit 1 on drift; never writes)
  --list-sections    Print valid section names, one per line
  --help             Show this usage
"""


def write_update(*, stderr: bool = False) -> None:
    """Write the command usage to stdout, or to stderr on a caller mistake."""
    _write(TEXT, stderr=stderr)


def write_lockfile(*, stderr: bool = False) -> None:
    """Write the ``lockfile`` usage to stdout, or to stderr on a caller mistake."""
    _write(LOCKFILE_TEXT, stderr=stderr)


def _write(text: str, *, stderr: bool) -> None:
    """Write ``text`` to the requested stream."""
    stream = sys.stderr if stderr else sys.stdout
    stream.write(text)
