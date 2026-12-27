"""Copy text to the system clipboard through one shared backend choice.

Prompt tooling in every harness reads this instead of detecting a clipboard per
platform, so there is one ordered backend list and one failure message.

Backends are tried in order: ``pbcopy`` on macOS, ``clip.exe`` on Windows,
``wl-copy`` then ``xclip -selection clipboard`` on Linux. ``NUCLEUS_CLIPBOARD_BACKEND``
names the backend outright for a test or a caller that already knows it.
"""

import os
import shutil
import sys

from nucleus.core import stream
from nucleus.core.cli import Parsed

"""Public API of this module."""
__all__ = ("ClipboardError", "backend", "copy", "run")

"""The backends, in the order a host tries them."""
_BACKENDS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("pbcopy", ()),
    ("clip.exe", ()),
    ("wl-copy", ()),
    ("xclip -selection clipboard", ("xclip", "-selection", "clipboard")),
)

"""The variable that names a backend outright."""
_OVERRIDE = "NUCLEUS_CLIPBOARD_BACKEND"

"""The label every clipboard command line carries."""
_LABEL = "copy-to-clipboard"


class ClipboardError(Exception):
    """No backend could take the text."""


def backend(environ: dict[str, str]) -> tuple[str, ...]:
    """Return the argv that copies, honouring the override when it names one."""
    named = environ.get(_OVERRIDE, "")
    if named:
        for label, argv in _BACKENDS:
            if label == named:
                return (label, *argv) if not argv else argv
        msg = f"clipboard backend unavailable: {named}"
        raise ClipboardError(msg)
    for label, argv in _BACKENDS:
        if shutil.which(label.split()[0]) is not None:
            return (label, *argv) if not argv else argv
    msg = "no clipboard backend available (tried pbcopy, clip.exe, wl-copy, xclip)"
    raise ClipboardError(msg)


def copy(text: str, *, environ: dict[str, str]) -> None:
    """Copy ``text``, raising ``ClipboardError`` when no backend can take it."""
    argv = backend(environ)
    # WHY: argv comes from the fixed backend table.
    try:
        completed = stream.run(
            argv,
            display=stream.Display.LIVE,
            label=_LABEL,
            input=text,
            check=False,
            out=sys.stderr,
            err=sys.stderr,
        )
    except OSError as cause:
        msg = f"clipboard backend failed: {argv[0]} ({cause})"
        raise ClipboardError(msg) from cause
    if completed.returncode != 0:
        detail = completed.stderr.strip()
        msg = f"clipboard backend failed: {argv[0]}"
        if detail:
            msg = f"{msg} ({detail})"
        raise ClipboardError(msg)


def run(parsed: Parsed) -> int:
    """Copy stdin to the clipboard and return 0, or report the failure and return 1."""
    del parsed
    text = sys.stdin.read() if sys.stdin is not None else ""
    try:
        copy(text, environ=dict(os.environ))
    except ClipboardError as cause:
        sys.stderr.write(f"nucleus utils copy-to-clipboard: error: {cause}\n")
        return 1
    return 0
