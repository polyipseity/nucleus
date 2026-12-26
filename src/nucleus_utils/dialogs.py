"""Best-effort desktop feedback for files the user asked to process.

A GUI caller discards stdout and stderr, so a modal dialog is the only feedback
the user cannot miss. Every path here is best-effort: the work is already done
and a missing notifier must not turn a successful run into a failure.
"""

import contextlib
import os
import shutil
import sys

from nucleus.core import stream

"""Public API of this module."""
__all__ = ("notify", "popup")

"""The AppleScript body a popup runs, with the title and body passed as argv."""
_OSASCRIPT_POPUP = (
    "display dialog (item 2 of argv) with title (item 1 of argv) "
    'buttons {"OK"} default button "OK" with icon caution'
)

"""The AppleScript body a notification runs, with the title and body as argv."""
_OSASCRIPT_NOTIFICATION = (
    "display notification (item 2 of argv) with title (item 1 of argv)"
)

"""The label every best-effort notifier command line carries."""
_LABEL = "notify"

"""The Windows MessageBox the notification and popup paths share.

WHY: one static line, the embedded-content exception for content under ten
lines. Title and body arrive through the environment, never through the script
text, so a filename cannot change what PowerShell executes.
"""
_WINDOWS_MESSAGE = (
    "Add-Type -AssemblyName System.Windows.Forms; "
    "[System.Windows.Forms.MessageBox]::Show("
    "$env:NUCLEUS_UI_BODY, $env:NUCLEUS_UI_TITLE, 'OK', 'Information') > $null"
)

"""The environment key that carries the dialog title."""
_WINDOWS_TITLE = "NUCLEUS_UI_TITLE"

"""The environment key that carries the dialog body."""
_WINDOWS_BODY = "NUCLEUS_UI_BODY"


def popup(title: str, body: str) -> None:
    """Show one modal dialog, falling back to a notification when no dialog tool exists."""
    argv = _popup_argv(title, body)
    if argv is not None:
        _attempt(argv, title, body)
        return
    notify(title, body)


def notify(title: str, body: str) -> None:
    """Post one transient notification through whatever the host provides."""
    argv = _notification_argv(title, body)
    if argv is not None:
        _attempt(argv, title, body)


def _popup_argv(title: str, body: str) -> tuple[str, ...] | None:
    """Return the modal-dialog argv for this host, or ``None`` when it has no dialog tool."""
    if sys.platform == "win32":
        return _windows_argv(title, body)
    osascript = shutil.which("osascript")
    if osascript is not None:
        return _osascript_argv(osascript, _OSASCRIPT_POPUP, title, body)
    zenity = shutil.which("zenity")
    if zenity is not None:
        return (zenity, "--info", f"--title={title}", f"--text={body}")
    kdialog = shutil.which("kdialog")
    if kdialog is not None:
        return (kdialog, "--title", title, "--msgbox", body)
    return None


def _notification_argv(title: str, body: str) -> tuple[str, ...] | None:
    """Return the notification argv for this host, or ``None`` when it has no notifier."""
    if sys.platform == "win32":
        return _windows_argv(title, body)
    osascript = shutil.which("osascript")
    if osascript is not None:
        return _osascript_argv(osascript, _OSASCRIPT_NOTIFICATION, title, body)
    notify_send = shutil.which("notify-send")
    if notify_send is not None:
        return (notify_send, title, body)
    return None


def _osascript_argv(
    osascript: str, script: str, title: str, body: str
) -> tuple[str, ...]:
    """Return an argv-only AppleScript call so a filename is never script source."""
    return (
        osascript,
        "-e",
        "on run argv",
        "-e",
        script,
        "-e",
        "end run",
        title,
        body,
    )


def _windows_argv(title: str, body: str) -> tuple[str, ...] | None:
    """Return the PowerShell MessageBox argv, or ``None`` when ``pwsh`` is absent."""
    pwsh = shutil.which("pwsh")
    if pwsh is None:
        return None
    return (pwsh, "-NoProfile", "-NonInteractive", "-Command", _WINDOWS_MESSAGE)


def _attempt(argv: tuple[str, ...], title: str, body: str) -> None:
    """Run a notifier, ignoring a failure or a non-zero status.

    WHY: every notifier is best-effort so the completed work stands; a locked
    screen or a disabled notification service is not an error the caller can
    act on.
    """
    env: dict[str, str] | None = None
    if sys.platform == "win32":
        merged = dict(os.environ)
        merged[_WINDOWS_TITLE] = title
        merged[_WINDOWS_BODY] = body
        env = merged
    with contextlib.suppress(OSError):
        stream.run(
            argv,
            display=stream.Display.HIDDEN,
            label=_LABEL,
            reason=stream.HiddenReason.BACKGROUND,
            env=env,
            check=False,
            stdio=stream.Stdio.DEVNULL,
        )
