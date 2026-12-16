"""``strip-metadata``: mat2 for OOXML, exiftool for everything else.

The command backs an input up first, then strips metadata in place, so an
interrupt leaves either the original or the stripped file. A GUI caller gets
one aggregated dialog listing every input that was not processed; a terminal
caller gets one notification per skipped input.
"""

import shutil
import sys
from pathlib import Path

from nucleus.core import process, stream
from nucleus_utils import usage
from nucleus_utils.console import error, say, warn
from nucleus_utils.dialogs import notify, popup

"""Public API of this module."""
__all__ = ("run",)

"""The OOXML extensions mat2 can strip in place."""
_OOXML = frozenset({".docx", ".pptx", ".xlsx"})

"""The legacy OLE2 extensions no command-line writer supports."""
_OLE2 = frozenset({".doc", ".ppt", ".xls"})

"""How many skipped inputs one dialog lists before it summarizes the rest."""
_DIALOG_LIMIT = 10


def run(args: tuple[str, ...]) -> int:
    """Parse ``args``, strip metadata from every named file, and return the exit code."""
    remove_backup = False
    dialog = False
    files: list[str] = []
    for token in args:
        if token in ("-h", "--help"):
            sys.stdout.write(usage.COMMAND)
            return 0
        if token == "--rm-bak":
            remove_backup = True
        elif token == "--dialog":
            dialog = True
        elif token.startswith("-"):
            warn(f"unknown option: {token}")
            return 1
        else:
            files.append(token)

    if not files:
        sys.stderr.write(usage.COMMAND)
        return 1

    # Resolve both tools once, before the loop, so a missing tool is a warning
    # per input rather than a different failure halfway through.
    mat2 = shutil.which("mat2")
    exiftool = shutil.which("exiftool")

    unprocessed: list[tuple[str, str]] = []
    processed = 0
    failed = 0
    for raw in files:
        if not Path(raw).is_file():
            warn(f"skipping non-file: {raw}")
            unprocessed.append(("not a file", raw))
            continue

        backup = f"{raw}.bak"
        if Path(backup).exists():
            error(f"backup already exists, refusing to overwrite: {backup}")
            unprocessed.append(("a .bak backup already exists", raw))
            failed += 1
            continue

        # WHY: fold the suffix's case: Windows resolves a context-menu target
        # as REPORT.DOCX, and the PowerShell twin this module replaced matched
        # suffixes case-insensitively, so an upper-case OOXML name still takes
        # the mat2 branch there.
        suffix = Path(raw).suffix.lower()
        if suffix in _OOXML:
            if mat2 is None:
                warn(f"mat2 not found in PATH, cannot strip OOXML metadata: {raw}")
                unprocessed.append(("mat2 is not installed", raw))
                continue
            argv = (mat2, "--inplace", "--unknown-members", "keep", raw)
            processed, failed = _strip(
                argv,
                raw,
                backup,
                remove_backup,
                processed,
                failed,
                unprocessed,
            )
        elif suffix in _OLE2:
            warn(f"skipping legacy OLE2 (no CLI tool can write this format): {raw}")
            unprocessed.append(("legacy OLE2 is not supported", raw))
            if not dialog:
                notify(
                    "strip metadata",
                    f"Skipped legacy OLE2 (unsupported format): {raw}",
                )
        elif suffix == ".pdf":
            warn(f"skipping PDF (strip-metadata does not support PDF files): {raw}")
            unprocessed.append(("PDF files are not supported", raw))
            if not dialog:
                notify("strip metadata", f"Skipped PDF (not supported): {raw}")
        else:
            if exiftool is None:
                warn(f"exiftool not found in PATH, cannot strip metadata: {raw}")
                unprocessed.append(("exiftool is not installed", raw))
                continue
            argv = (exiftool, "-all=", "--icc_profile:all", "-overwrite_original", raw)
            processed, failed = _strip(
                argv,
                raw,
                backup,
                remove_backup,
                processed,
                failed,
                unprocessed,
            )

    # Report once, after every input has been attempted: the --dialog caller
    # has no terminal to read per-file warnings.
    if dialog and unprocessed:
        popup("strip metadata", _summary(processed, len(files), unprocessed))
    return 0 if failed == 0 else 1


def _strip(
    argv: tuple[str, ...],
    raw: str,
    backup: str,
    remove_backup: bool,
    processed: int,
    failed: int,
    unprocessed: list[tuple[str, str]],
) -> tuple[int, int]:
    """Back up ``raw``, run ``argv`` in place, and return the updated counters."""
    shutil.copy2(raw, backup)
    try:
        completed = process.run(argv, check=False)
    except OSError as exc:
        error(f"cannot run {argv[0]}: {exc}")
        completed = None
    # WHY: the tool's own message is the diagnostic, so it is printed before
    # the restore branch and a failure still explains itself.
    if completed is not None:
        stream.forward_text(sys.stdout, completed.stdout)
        stream.forward_text(sys.stderr, completed.stderr)
    if completed is None or completed.returncode != 0:
        Path(backup).replace(raw)
        error(f"metadata stripping failed, restored original: {raw}")
        unprocessed.append(("metadata stripping failed, original restored", raw))
        return processed, failed + 1
    if remove_backup:
        Path(backup).unlink(missing_ok=True)
    say(f"stripped metadata: {raw}")
    notify("strip metadata", f"Stripped metadata: {raw}")
    return processed + 1, failed


def _summary(processed: int, total: int, unprocessed: list[tuple[str, str]]) -> str:
    """Render the one dialog body: counts, up to ten bullets, and the remainder."""
    lines = [
        f"Stripped metadata from {processed} of {total} file(s).",
        "",
        f"Not processed ({len(unprocessed)}):",
    ]
    for reason, raw in unprocessed[:_DIALOG_LIMIT]:
        lines.append(f"• {Path(raw).name} — {reason}")
    if len(unprocessed) > _DIALOG_LIMIT:
        lines.append(f"... and {len(unprocessed) - _DIALOG_LIMIT} more.")
    return "\n".join(lines) + "\n"
