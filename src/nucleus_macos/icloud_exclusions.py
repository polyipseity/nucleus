"""Mark matching iCloud directories with the FileProvider ignore xattr."""

import json
import os
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Literal

from nucleus_logs import activity
from nucleus_macos import _support

"""Public API of this module."""
__all__ = ("ATTRIBUTE", "NAME", "run")

"""The attribute FileProvider reads to keep a directory out of iCloud sync."""
ATTRIBUTE = "com.apple.fileprovider.ignore#P"

"""The activation step name."""
NAME = "macos-configure-icloud-exclusions"

"""The iCloud activity integration name."""
_INTEGRATION = "iCloud"

"""The structured iCloud activity event log identity."""
_EVENT_LOG = "shell-iCloud.events"


def run(argv: Sequence[str]) -> int:
    """Apply the exclusion attribute under every configured managed root."""
    if len(argv) != 4:
        _support.fail(
            NAME,
            "usage: macos-configure-icloud-exclusions <jq> <find> "
            "<excluded-dirs-json> <managed-roots-json>",
        )
    names = _strings(argv[2])
    roots = _strings(argv[3])
    started = time.monotonic()
    home = _support.home()
    root_paths: list[Path] = []
    for relative in roots:
        if not relative:
            continue
        root = home / relative
        if root.is_dir():
            root_paths.append(root)
    if not names or not root_paths:
        return 0
    scan_reporter = _reporter()
    activity.append_event(
        _EVENT_LOG, scan_reporter.scan("start", roots=len(root_paths))
    )
    plain = activity.Reporter(_INTEGRATION)
    wanted = set(names)
    changed = 0
    unchanged = 0
    errors = 0
    last_error: str | None = None
    for root in root_paths:
        root_changed, root_unchanged, root_errors, root_error = _apply(
            root, wanted, plain
        )
        changed += root_changed
        unchanged += root_unchanged
        errors += root_errors
        if root_error is not None:
            last_error = root_error
    activity.append_event(
        _EVENT_LOG,
        scan_reporter.scan(
            "end",
            roots=len(root_paths),
            scanned=changed + unchanged + errors,
            changed=changed,
            unchanged=unchanged,
            errors=errors,
        ),
    )
    elapsed = int(time.monotonic() - started)
    if changed > 0:
        _support.say(
            NAME, f"iCloud exclusion applied to {changed} directories in {elapsed}s"
        )
    if errors > 0:
        raise _support.ActivationError(last_error or "iCloud exclusion scan failed")
    return 0


def _reporter() -> activity.Reporter:
    """Return the iCloud reporter with its structured event log."""
    return activity.Reporter(_INTEGRATION, _EVENT_LOG)


def _strings(document: str) -> list[str]:
    """Decode a JSON array of strings, failing loudly on any other shape."""
    try:
        decoded = json.loads(document)
    except json.JSONDecodeError as cause:
        _support.fail(NAME, f"invalid JSON: {cause}")
    if not isinstance(decoded, list):
        _support.fail(NAME, "expected a JSON array of strings")
    items: list[str] = []
    for item in decoded:
        if not isinstance(item, str):
            _support.fail(NAME, "expected a JSON array of strings")
        items.append(item)
    return items


def _apply(
    root: Path, wanted: set[str], reporter: activity.Reporter
) -> tuple[int, int, int, str | None]:
    """Tag matching directories under ``root`` and count target outcomes."""
    changed = 0
    unchanged = 0
    errors = 0
    last_error: str | None = None
    for directory, subdirectories, _files in os.walk(root):
        if Path(directory).name not in wanted:
            continue
        subdirectories.clear()
        outcome, message = _mark_directory(Path(directory), reporter)
        if outcome == "changed":
            changed += 1
        elif outcome == "unchanged":
            unchanged += 1
        else:
            errors += 1
            last_error = message
    return changed, unchanged, errors, last_error


def _mark_directory(
    path: Path, reporter: activity.Reporter
) -> tuple[Literal["changed", "unchanged", "error"], str]:
    """Mark one matching directory and report its plain outcome without terminal output."""
    probe = _support.capture(
        (_support.XATTR, "-p", ATTRIBUTE, str(path)), label=_INTEGRATION
    )
    if probe.stdout.strip() == "1":
        message = f"unchanged {path}"
        record = reporter.target(str(path), "unchanged", message=message)
        reporter.record(record, message=message, show=False)
        return "unchanged", message
    written = _support.capture(
        (_support.XATTR, "-w", ATTRIBUTE, "1", str(path)), label=_INTEGRATION
    )
    if written.returncode == 0:
        message = f"marked {path}"
        record = reporter.target(str(path), "changed", message=message)
        reporter.record(record, message=message, show=False)
        return "changed", message
    message = f"failed to mark iCloud exclusion for {path}"
    reporter.error(message)
    return "error", message
