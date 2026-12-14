"""The activation hooks ``nucleus apply internal <hook>`` dispatches.

nix-darwin's ``extraActivation`` entry keeps its name and position as a shell
trampoline that passes one JSON document of paths and values (D77, D100); the
ordered steps it runs live here so their bodies are Python rather than
Nix-embedded shell.
"""

import os
import sys
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import cast

from nucleus.core import fs, jsonio, output, process, roots
from nucleus.core.jsonio import JSON
from nucleus.core.output import Level
from nucleus.core.platform_ import Host
from nucleus_logs import console as logs_console
from nucleus_logs import tree
from nucleus_logs.console import LogsError
from nucleus_utils import configs

if sys.platform != "win32":
    import pwd

"""Public API of this module."""
__all__ = (
    "ActivationPaths",
    "configure_xcode_select",
    "converge_toolchain_links",
    "ensure_local_install_dirs",
    "ensure_nucleus_roots",
    "provision_homebrew_gcc16",
    "provision_log_tree",
    "run",
)

"""The label every hook error line carries."""
_COMMAND = "apply"

"""The console device whose owner is the logged-in macOS user."""
_CONSOLE_DEVICE = "/dev/console"

"""The user name that means no console session is attached."""
_ROOT_USER = "root"

"""The ``/usr/local`` directories the source-built ntfs-3g build consumes."""
_LOCAL_INSTALL_DIRS = (Path("/usr/local/include"), Path("/usr/local/lib"))

"""The binary the macOS activation switches the active developer directory with."""
_XCODE_SELECT = "/usr/bin/xcode-select"

"""The Homebrew binary directory the gcc-16 compiler shim lands in."""
_HOMEBREW_BIN = Path("/opt/homebrew/bin")

"""The compiler shim name Homebrew's compiler selection locates."""
_GCC16_NAME = "gcc-16"


@dataclass(frozen=True, slots=True)
class ActivationPaths:
    """The paths and values the ``extraActivation`` steps read from JSON."""

    system_log_dir: Path
    """The SYSTEM log root."""

    system_log_dirs: tuple[str, ...]
    """The SYSTEM log subdirectories the services declare."""

    user_log_dirs: tuple[str, ...]
    """The USER log subdirectories, including replica-sync log dirs."""

    chown_log_dirs: tuple[str, ...]
    """The SYSTEM log subdirectories chowned to the console user."""

    user_log_dir_suffix: str
    """The USER log root relative to the user's home, as declared."""

    apple_sdk_enhanced: Path
    """The enhanced apple-sdk root xcode-select switches to."""

    toolchain_link_dir: Path
    """The directory holding the stable toolchain links."""

    toolchain_targets_json: str
    """The JSON object mapping each toolchain link name to its target."""


"""One activation step: it returns 0 on success or its non-zero exit code."""
type Step = Callable[[ActivationPaths], int]


def run(hook: str, paths: Path) -> int:
    """Run ``hook``'s steps in order, stopping at the first non-zero exit code.

    ``paths`` is the JSON document the activation trampoline passed. An unknown
    hook is a hard error naming the hook and the known hooks, never a silent
    success.
    """
    steps = _HOOKS.get(hook)
    if steps is None:
        known = ", ".join(sorted(_HOOKS))
        _error(f"unknown activation hook '{hook}' (known: {known})")
        return 1
    try:
        resolved = _read_paths(paths)
    except (OSError, ValueError) as error:
        _error(f"cannot read activation paths {paths}: {error}")
        return 1
    for name in steps:
        step = _STEPS[name]
        try:
            code = step(resolved)
        except OSError as error:
            _error(f"activation step '{name}' failed: {error}")
            return 1
        if code != 0:
            return code
    return 0


def ensure_local_install_dirs(_paths: ActivationPaths) -> int:
    """Create ``/usr/local/include`` and ``/usr/local/lib``.

    WHY: the source-built ntfs-3g consumes its fuse-t provider under
    ``/usr/local`` (``lib/libfuse-t.dylib``, ``include/fuse``), so both parent
    directories are created here instead of relying on whatever installed the
    provider.
    """
    for directory in _LOCAL_INSTALL_DIRS:
        fs.ensure_dir(directory)
    return 0


def _console_user_home() -> tuple[str, str] | None:
    """Return the console user's name and home directory, or ``None``.

    Resolves the owner of ``/dev/console`` with ``os.stat`` and ``pwd``. Windows
    has no POSIX console ownership, so it returns ``None``.
    """
    if sys.platform == "win32" or not hasattr(pwd, "getpwuid"):
        return None
    try:
        console = os.stat(_CONSOLE_DEVICE)
        entry = pwd.getpwuid(console.st_uid)
    except OSError, KeyError:
        return None
    return entry.pw_name, entry.pw_dir


def ensure_nucleus_roots(_paths: ActivationPaths) -> int:
    """Create the console user's nucleus roots and ``~/.nucleus`` hub.

    The console user is unknown at eval time, so resolve it from the owner of
    ``/dev/console`` with ``os.stat`` and ``pwd``. Skip when the user is root
    or cannot be resolved, because activation can run before anyone logs in and
    a tree under root's home is one no service reads.
    """
    resolved = _console_user_home()
    if resolved is None:
        return 0
    user, home_dir = resolved
    if user in ("", _ROOT_USER) or not home_dir:
        return 0
    home = Path(home_dir)
    roots.create_user_roots(Host.MACOS, home, user)
    roots.create_hub(Host.MACOS, home, user)
    return 0


def provision_log_tree(paths: ActivationPaths) -> int:
    """Create the SYSTEM and USER log directories and chown the user tree.

    This is the behaviour of ``nucleus-logs provision-tree`` with the values the
    Nix text passed. WHY imperative: Home Manager orders activation
    alphabetically, not by dependency, so this must run after the root symlinks
    resolve.
    """
    log_tree = tree.Tree(
        system_root=paths.system_log_dir,
        system_subdirs=paths.system_log_dirs,
        user_subdirs=paths.user_log_dirs,
        chown_subdirs=paths.chown_log_dirs,
        user_root=paths.user_log_dir_suffix,
        user_home="",
        owner="",
    )
    try:
        tree.provision(log_tree)
    except LogsError as error:
        if not error.reported:
            logs_console.error_line(str(error))
        return error.code
    return 0


def configure_xcode_select(paths: ActivationPaths) -> int:
    """Select the enhanced apple-sdk as the active developer directory.

    WHY before nix-darwin homebrew: brew bundle validates the selected
    developer dir (Xcode >= 27.0 on macOS 27), so the versioned
    apple-sdk-enhanced shim must be selected before homebrew activation runs.
    """
    completed = process.run(
        (_XCODE_SELECT, "--switch", str(paths.apple_sdk_enhanced)), check=False
    )
    if completed.stdout:
        sys.stdout.write(completed.stdout)
    if completed.stderr:
        sys.stderr.write(completed.stderr)
    return completed.returncode


def converge_toolchain_links(paths: ActivationPaths) -> int:
    """Converge the stable SYSTEM-root toolchain links to this generation.

    This is the behaviour of ``nucleus-utils configs converge-toolchain-links``
    with the link dir and targets JSON the Nix text passed. WHY before
    nix-darwin homebrew: brew bundle aborts activation on failure, so a
    postActivation-only pass can leave the stable apple-sdk link
    (DEVELOPER_DIR/SDKROOT) behind the newly selected xcode-select dev dir.
    Converging here keeps them consistent for bundle-time consumers and on
    rerun recovery without masking brew/homebrew failures; the command is
    idempotent and exits non-zero on real conflicts, and postActivation
    convergence remains the end-state pass.
    """
    return configs.run(
        (
            "converge-toolchain-links",
            str(paths.toolchain_link_dir),
            paths.toolchain_targets_json,
        )
    )


def provision_homebrew_gcc16(paths: ActivationPaths) -> int:
    """Link ``/opt/homebrew/bin/gcc-16`` to the enhanced SDK's Nix gcc.

    WHY Homebrew 7 compiler selection (clang, then gcc 8..16) rejects clang
    here because ``DevelopmentTools.clang_build_version`` is null
    (``/usr/bin/clang`` aborts SIGABRT under the Nix-selected developer dir and
    Nix clang output is not an Apple build version), and ``locate()`` cannot
    resolve gcc-N via ``/usr/bin`` or xcrun (xcrun also aborts) when no CLT,
    real Xcode, or brewed gcc is installed. Providing
    ``$HOMEBREW_PREFIX/bin/gcc-16`` as a symlink to the Nix gcc wrapper in the
    enhanced SDK makes ``locate("gcc-16")`` and gcc_version succeed, so formula
    build-env/compiler selection works for openai/tools/softnet without
    installing CLT, making a real Xcode the default dev dir, or running
    ``brew install gcc``. Runs in extraActivation so it is in place before
    nix-darwin's homebrew activation/brew bundle phase.
    """
    link = _HOMEBREW_BIN / _GCC16_NAME
    target = paths.apple_sdk_enhanced / "usr" / "bin" / "gcc"
    fs.ensure_dir(_HOMEBREW_BIN)
    if link.exists() and not link.is_symlink():
        sys.stderr.write(
            f"activation: refusing to replace non-symlink {link}; "
            f"expected Homebrew-locatable gcc-16 symlink to {target}\n"
        )
        return 1
    if link.is_symlink():
        if link.readlink() == target:
            return 0
        link.unlink()
    link.symlink_to(target)
    return 0


"""The step functions keyed by the name the hook table lists."""
_STEPS: Mapping[str, Step] = MappingProxyType(
    {
        "ensure_local_install_dirs": ensure_local_install_dirs,
        "ensure_nucleus_roots": ensure_nucleus_roots,
        "provision_log_tree": provision_log_tree,
        "configure_xcode_select": configure_xcode_select,
        "converge_toolchain_links": converge_toolchain_links,
        "provision_homebrew_gcc16": provision_homebrew_gcc16,
    }
)

"""The hooks ``nucleus apply internal`` can run, each with its ordered step names."""
_HOOKS: Mapping[str, tuple[str, ...]] = MappingProxyType(
    {
        "extraActivation": (
            "ensure_local_install_dirs",
            "ensure_nucleus_roots",
            "provision_log_tree",
            "configure_xcode_select",
            "converge_toolchain_links",
            "provision_homebrew_gcc16",
        )
    }
)


def _read_paths(path: Path) -> ActivationPaths:
    """Parse the activation paths document at ``path`` into typed fields.

    Raises:
        OSError: When the document cannot be read.
        ValueError: When the document is not an object with the expected keys.
    """
    document = jsonio.read(path)
    if not isinstance(document, Mapping):
        raise ValueError(f"{path}: expected a JSON object")
    # WHY the cast: narrowing `JSON`'s `Mapping` member drops its type arguments.
    fields = cast("Mapping[str, JSON]", document)
    return ActivationPaths(
        system_log_dir=_path(fields, "systemLogDir"),
        system_log_dirs=_strings(fields, "systemLogDirs"),
        user_log_dirs=_strings(fields, "userLogDirs"),
        chown_log_dirs=_strings(fields, "chownLogDirs"),
        user_log_dir_suffix=_string(fields, "userLogDirSuffix"),
        apple_sdk_enhanced=_path(fields, "appleSdkEnhanced"),
        toolchain_link_dir=_path(fields, "toolchainLinkDir"),
        toolchain_targets_json=_string(fields, "toolchainTargetsJson"),
    )


def _field(fields: Mapping[str, JSON], key: str) -> JSON:
    """Return ``fields[key]``, raising when the document omits the key."""
    if key not in fields:
        raise ValueError(f"missing key '{key}'")
    return fields[key]


def _string(fields: Mapping[str, JSON], key: str) -> str:
    """Return the string value of ``key``, raising when it is not a string."""
    value = _field(fields, key)
    if not isinstance(value, str):
        raise ValueError(f"'{key}' must be a string")
    return value


def _path(fields: Mapping[str, JSON], key: str) -> Path:
    """Return the non-empty path string of ``key`` as a ``Path``."""
    value = _string(fields, key)
    if not value:
        raise ValueError(f"'{key}' must be a non-empty path")
    return Path(value)


def _strings(fields: Mapping[str, JSON], key: str) -> tuple[str, ...]:
    """Return the string-array value of ``key``, raising on any non-string."""
    value = _field(fields, key)
    if not isinstance(value, list):
        raise ValueError(f"'{key}' must be an array of strings")
    items: list[str] = []
    for item in value:
        if not isinstance(item, str):
            raise ValueError(f"'{key}' must be an array of strings")
        items.append(item)
    return tuple(items)


def _error(message: str) -> None:
    """Write one F1 error line under this command's label."""
    output.emit(
        _COMMAND,
        message,
        level=Level.ERROR,
        palette=output.palette(),
        stdout=sys.stdout,
        stderr=sys.stderr,
    )
