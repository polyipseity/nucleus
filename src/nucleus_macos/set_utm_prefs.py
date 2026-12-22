"""Provision UTM's global preferences for the console user.

Renderer backend, server settings, capture keys, and screenshot policy are all
written into the app's own domain.

WHY the container plist: UTM is sandboxed, so its preferences live in the app
container (``~/Library/Containers/com.utmapp.UTM/Data/Library/Preferences/``)
rather than ``~/Library/Preferences``; cfprefsd resolves the domain there when
the write runs as the console user. ``NoSaveScreenshot = true``, plus the VM
provisioning purge of ``screenshot.png``, keeps VM bundles free of stale
screenshots.
"""

from collections.abc import Sequence
from pathlib import Path

from nucleus_macos import _support

"""Public API of this module."""
__all__ = ("APP_PATH", "NAME", "PREFS", "run")

"""The activation step name."""
NAME = "macos-set-utm-prefs"

"""The label every line from this step carries."""
_LABEL = "utm"

"""The app whose preferences are written."""
APP_PATH = Path("/Applications/UTM.app")

"""The sandboxed preference file, relative to the user's home directory.

WHY the file itself and not just the domain: a UTM that has never launched has no
registered container, so the write has to name the plist directly.
"""
CONTAINER_PREFS = Path(
    "Library/Containers/com.utmapp.UTM/Data/Library/Preferences/com.utmapp.UTM.plist"
)

"""The declared preferences, as ``defaults`` flag-value pairs."""
PREFS = (
    ("KeepRunningAfterLastWindowClosed", "-bool", "false"),
    ("HideDockIcon", "-bool", "false"),
    ("ShowMenuIcon", "-bool", "false"),
    ("PreventIdleSleep", "-bool", "false"),
    ("NoQuitConfirmation", "-bool", "true"),
    ("NoUsbPrompt", "-bool", "true"),
    ("NoCursorCaptureAlert", "-bool", "true"),
    ("NoScreenshot", "-bool", "false"),
    ("NoSaveScreenshot", "-bool", "true"),
    ("FullScreenAutoCapture", "-bool", "true"),
    ("WindowFocusAutoCapture", "-bool", "false"),
    ("OptionAsMetaKey", "-bool", "false"),
    ("CtrlRightClick", "-bool", "false"),
    ("InvertScroll", "-bool", "false"),
    ("HandleInitialClick", "-bool", "false"),
    ("AlternativeCaptureKey", "-bool", "false"),
    ("IsCapsLockKey", "-bool", "false"),
    ("IsNumLockForced", "-bool", "false"),
    ("IsCtrlCmdSwapped", "-bool", "false"),
    ("IsISOKeySwapped", "-bool", "false"),
    ("IsRegenerateMACOnClone", "-bool", "true"),
    ("UseFileLock", "-bool", "true"),
    ("ServerAutostart", "-bool", "false"),
    ("ServerAutoblock", "-bool", "true"),
    ("ServerExternal", "-bool", "false"),
    ("ServerPasswordRequired", "-bool", "false"),
    ("QEMURendererBackend", "-int", "0"),
    ("QEMUVulkanDriver", "-int", "0"),
    ("QEMUDirectXDriver", "-int", "0"),
    ("QEMURendererFPSLimit", "-int", "0"),
    ("QEMUSoundBackend", "-int", "0"),
    ("ServerPort", "-int", "0"),
    ("ServerPassword", "-string", ""),
)


def run(argv: Sequence[str]) -> int:
    """Write every declared preference into the console user's UTM domain."""
    if argv:
        _support.error(_LABEL, f"unexpected argument {argv[0]!r}")
        return 2
    user = _support.console_user()
    if user is None:
        _support.say(
            _LABEL, "no active non-root console user; skipping UTM preferences."
        )
        return 0
    if not APP_PATH.is_dir():
        return 0
    container = Path("/Users") / user.name / CONTAINER_PREFS
    for key, flag, value in PREFS:
        _write(user, key, flag, value, container)
    return 0


def _write(
    user: _support.ConsoleUser,
    key: str,
    flag: str,
    value: str,
    container: Path,
) -> None:
    """Write one preference into the domain, or into the unregistered container."""
    if container.is_file():
        # WHY: the container is already registered, so the write goes through
        # cfprefsd and the domain resolves to it.
        _checked(
            user, key, (_support.DEFAULTS, "write", "com.utmapp.UTM", key, flag, value)
        )
        return
    # WHY: UTM has never launched, so its sandbox container does not exist. Create
    # the directory as the user, then write the plist directly; cfprefsd adopts it
    # at first launch.
    created = _support.run(
        _support.asuser(user, ("/bin/mkdir", "-p", str(container.parent)))
    )
    if created.returncode != 0:
        _support.fail(
            _LABEL,
            f"failed to create container prefs directory for user {user.name!r}.",
        )
    _checked(user, key, (_support.DEFAULTS, "write", str(container), key, flag, value))


def _checked(user: _support.ConsoleUser, key: str, argv: tuple[str, ...]) -> None:
    """Run one write as the console user, failing on a refused write."""
    completed = _support.run(_support.asuser(user, argv))
    if completed.returncode != 0:
        _support.fail(
            _LABEL, f"failed to set preference {key!r} for user {user.name!r}."
        )
