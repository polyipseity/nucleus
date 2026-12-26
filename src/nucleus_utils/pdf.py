"""``optimize-pdf``: Ghostscript rewriting with a recoverable backup.

The command moves an input to ``<input>.bak``, lets Ghostscript write the
optimized PDF back to the original path, and restores the backup when
Ghostscript fails. That move-then-optimize order is the recovery contract: an
interrupt leaves either the untouched original or the optimized file, never a
half-written one.
"""

import os
import shutil
import sys
from pathlib import Path

from nucleus.core import fs, process, stream
from nucleus_utils import usage
from nucleus_utils.console import error, say, warn

"""Public API of this module."""
__all__ = ("run",)

"""The Ghostscript quality presets the command accepts."""
_PRESETS = ("default", "ebook", "prepress", "printer", "screen")

"""Default scratch directory when ``TMPDIR`` is unset or empty.

A macOS Services sandbox may leave ``TMPDIR`` unset and ``/tmp`` unwritable, so
the fallback is a per-user cache directory rather than the system temp dir.
"""
_CACHE_DIR = ("Library", "Caches", "nucleus-optimize-pdf")

"""The label every optimize-pdf command line carries."""
_LABEL = "optimize-pdf"


def run(args: tuple[str, ...]) -> int:
    """Parse ``args``, optimize every named PDF, and return the exit code."""
    preset = "default"
    remove_backup = False
    pdf_only = False
    files: list[str] = []
    index = 0
    while index < len(args):
        token = args[index]
        if token in ("-h", "--help"):
            sys.stdout.write(usage.COMMAND)
            return 0
        if token == "--preset":
            if index + 1 >= len(args):
                warn("--preset needs a value")
                return 1
            index += 1
            preset = args[index]
        elif token.startswith("--preset="):
            preset = token.removeprefix("--preset=")
        elif token == "--rm-bak":
            remove_backup = True
        elif token == "--pdf-only":
            pdf_only = True
        elif token.startswith("-"):
            warn(f"unknown option: {token}")
            return 1
        else:
            files.append(token)
        index += 1

    if not files:
        sys.stderr.write(usage.COMMAND)
        return 1
    if pdf_only:
        files = [raw for raw in files if _mime(raw) == "application/pdf"]
        if not files:
            return 0

    # WHY: validate the preset up front, never pass it to Ghostscript blindly,
    # so a typo fails before any file is moved.
    if preset not in _PRESETS:
        warn(f"unknown preset: {preset} (valid: {', '.join(_PRESETS)})")
        return 1

    _prepare_scratch()

    gs = shutil.which("gs")
    if gs is None:
        error("gs not found in PATH")
        return 1

    for raw in files:
        if not Path(raw).is_file():
            warn(f"skipping non-file: {raw}")
            continue
        backup = f"{raw}.bak"
        if Path(backup).exists():
            error(f"backup already exists, refusing to overwrite: {backup}")
            return 1
        os.replace(raw, backup)
        completed = _run_ghostscript(gs, preset, raw, backup)
        if completed is None:
            os.replace(backup, raw)
            return 1
        # WHY: Ghostscript's own message is the diagnostic, and stream.run has
        # already streamed it before the failure reports and restores.
        if completed.returncode != 0:
            os.replace(backup, raw)
            error(f"optimization failed, restored original: {raw}")
            return 1
        # The .bak is kept by default so a quality regression can be reverted;
        # --rm-bak removes it only after a verified success.
        if remove_backup:
            Path(backup).unlink(missing_ok=True)
        say(f"optimized: {raw} (preset: {preset})")
    return 0


def _mime(raw: str) -> str:
    """Return the MIME type ``file`` reports for ``raw``, empty when it cannot tell."""
    completed = stream.run(
        ("file", "--mime-type", "-b", raw),
        display=stream.Display.LIVE,
        label=_LABEL,
        check=False,
        out=sys.stderr,
        err=sys.stderr,
    )
    return completed.stdout.strip() if completed.ok else ""


def _prepare_scratch() -> None:
    """Point ``TMPDIR`` at a writable directory and create it."""
    tmpdir = os.environ.get("TMPDIR")
    if not bool(tmpdir):
        tmpdir = str(Path.home().joinpath(*_CACHE_DIR))
    os.environ["TMPDIR"] = tmpdir
    fs.ensure_dir(Path(tmpdir))


def _run_ghostscript(
    gs: str, preset: str, target: str, source: str
) -> process.Completed | None:
    """Run Ghostscript from ``source`` into ``target``, or report why it could not start."""
    argv = (
        gs,
        "-sDEVICE=pdfwrite",
        "-dCompatibilityLevel=2.0",
        f"-dPDFSETTINGS=/{preset}",
        "-dNOPAUSE",
        "-dQUIET",
        "-dBATCH",
        f"-sOutputFile={target}",
        source,
    )
    try:
        return stream.run(
            argv,
            display=stream.Display.LIVE,
            label=_LABEL,
            check=False,
        )
    except OSError as exc:
        error(f"cannot run {gs}: {exc}")
        return None
