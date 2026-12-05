"""The parsed option set ``nucleus vm`` dispatches on.

The shell kept these in two dozen globals filled by a two-pass parser. One
frozen record replaces them, so a subcommand receives the whole option set and
cannot observe a half-parsed line.
"""

from dataclasses import dataclass

"""Public API of this module."""
__all__ = ("ACTION", "Options")

"""The word that prints the usage text instead of dispatching."""
ACTION = "help"


@dataclass(frozen=True, slots=True)
class Options:
    """Every option the command line can set, with the shell's defaults."""

    action: str = ACTION
    arguments: tuple[str, ...] = ()
    dry_run: bool = False
    accept_gsi_license: bool = False
    windows_iso: str = ""
    windows_iso_source: str = "auto"
    windows_iso_retries: int = 0
    headless: bool = True
    accelerator: str = ""
    gc: bool = False
    gc_disabled: bool = False
    gc_data: bool = False
    force: bool = False
    allow_shrink: bool = False
    vm_dir_override: str = ""
    mido_patch_file: str = ""
    mido_script: str = ""
    json: bool = False
    repo_root: str = ""
