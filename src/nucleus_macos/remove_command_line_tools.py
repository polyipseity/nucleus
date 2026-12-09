"""Remove Apple's Command Line Tools install tree on each apply.

WHY: nucleus provisions a Nix-only toolchain (apple-sdk-enhanced + LLVM via
absolute CC/CXX/LD), so CLT files go unused and cost about 1 GB. The pkgutil
receipts on /Library/Apple/System are SIP-protected and stay, so Software Update
may still offer a CLT install.

Scope is /Library/Developer/CommandLineTools only: no Xcode.app, no receipts, no
other /Library/Developer path.
"""

import shutil
from collections.abc import Sequence
from datetime import datetime
from pathlib import Path

from nucleus_macos import _support

"""Public API of this module."""
__all__ = ("CLT_DIR", "DEFAULT_LOG_FILE", "NAME", "run")

"""The activation step name."""
NAME = "macos-remove-command-line-tools"

"""The label every line from this step carries."""
_LABEL = "command-line-tools"

"""The only tree this step may remove."""
CLT_DIR = Path("/Library/Developer/CommandLineTools")

"""Where the step logs when the caller names no file."""
DEFAULT_LOG_FILE = Path(
    "/Library/Application Support/nucleus/logs/command-line-tools.log"
)


def run(argv: Sequence[str]) -> int:
    """Remove the CLT tree, recording the outcome in the verbose log."""
    log_file = Path(argv[0]) if argv else DEFAULT_LOG_FILE
    _support.create_directory(log_file.parent, _LABEL, False)
    if not CLT_DIR.is_dir():
        _log(log_file, "install tree already absent")
        _support.say(_LABEL, "install tree already absent.")
        return 0
    try:
        shutil.rmtree(CLT_DIR)
    except OSError as cause:
        _log(log_file, f"failed to remove {CLT_DIR} ({cause})")
        _support.fail(_LABEL, f"failed to remove {CLT_DIR}.")
    _log(log_file, f"removed {CLT_DIR}")
    _support.say(_LABEL, f"removed {CLT_DIR}.")
    return 0


def _log(log_file: Path, message: str) -> None:
    """Append one timestamped line to the verbose log."""
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with log_file.open("a", encoding="utf-8") as handle:
        handle.write(f"[{stamp}] {_LABEL}: {message}\n")
