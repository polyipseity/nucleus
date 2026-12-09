"""The usage text ``nucleus cloud`` prints, byte-identical to the shell's.

``usage_std`` in ``src/scripts/lib/lib.sh`` wrote the first line from
``basename "$0"`` and the subcommand blocks after it; the shell entry point was
``cloud.sh``, so that is the name the port prints. Every subcommand parser shows
the same text, on stdout for ``--help`` and nowhere else.
"""

import sys
from typing import TextIO

"""Public API of this module."""
__all__ = ("TEXT", "write")

"""The usage text, exactly as ``scripts/cloud.sh`` printed it."""
TEXT = """usage: nucleus cloud setup|reset|sync|status|restart [options] | --list-replicas
  setup    Verify/create rclone remotes, validate credentials, sync display
           names, and optionally run nucleus apply.
  reset    Remove local replica data and rclone cache (local-only).
  sync     Pull-only replica sync (remote -> local).
  status   Show up/down per mount from the platform mount table, with the
           last 20 lines of each mount's log.
  restart  Stop the rclone process for each mount; the platform manager
           remounts it within 30 seconds.

  setup options:
    --apply|--no-apply  Run nucleus apply to converge cloud mount services
                         (default: --no-apply).

  reset options:
    --dry-run           Print planned removals instead of executing them.
    --replica-id ID     Reset only the replica with the given id.
    --repo-root PATH    Repo checkout used to find src/users/.

  sync options:
    --dry-run           Print planned sync commands instead of executing them.
    --replica-id ID     Sync only the replica with the given id.
    --repo-root PATH    Repo checkout used to find src/users/.

  status options:
    --json              Machine-readable JSON output.

  Common options:
    --list-replicas     Print configured replica ids, one per line.
    -h|--help           Show usage.
"""


def write(stream: TextIO | None = None) -> None:
    """Write the usage text to ``stream``, stdout by default."""
    (sys.stdout if stream is None else stream).write(TEXT)
