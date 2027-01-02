"""The activation hooks ``nucleus apply internal <hook>`` dispatches.

The macOS ``extraActivation`` and ``postActivation`` entries and the NixOS
``system.activationScripts`` entries are shell trampolines that each pass one
JSON document of paths and values; the ordered steps they run live here in
Python.
"""

import os
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import cast

from nucleus import Invocation
from nucleus.core import fs, jsonio, output, roots, stream, sudo
from nucleus.core.cli import Parsed
from nucleus.core.identity import Identity
from nucleus.core.jsonio import JSON
from nucleus.core.output import Level
from nucleus.core.platform_ import Host
from nucleus.core.progress import Progress
from nucleus_apply import stages
from nucleus_logs import console as logs_console
from nucleus_logs import tree
from nucleus_logs.console import LogsError
from nucleus_macos import (
    _support as macos_support,
)
from nucleus_macos import (
    app_autostart,
    charge_limit,
    menu_bar,
    set_linearmouse_prefs,
    set_utm_prefs,
    symlink_farm,
)
from nucleus_macos import (
    clear_finder_cache as clear_finder_cache_module,
)
from nucleus_macos import (
    configure_battery_policy as configure_battery_policy_module,
)
from nucleus_macos import (
    configure_caps_lock as configure_caps_lock_module,
)
from nucleus_macos import (
    configure_gimp_scroll_sensitivity as configure_gimp_scroll_sensitivity_module,
)
from nucleus_macos import (
    configure_menu_bar as configure_menu_bar_module,
)
from nucleus_macos import (
    configure_mission_control as configure_mission_control_module,
)
from nucleus_macos import (
    disable_spotlight as disable_spotlight_module,
)
from nucleus_macos import (
    remove_command_line_tools as remove_command_line_tools_module,
)
from nucleus_svc import cli as svc_cli
from nucleus_utils import configs, editors

if sys.platform != "win32":
    import pwd

"""Public API of this module."""
__all__ = (
    "SSH",
    "ActivationPaths",
    "clear_finder_cache",
    "configure_app_autostart",
    "configure_battery_policy",
    "configure_caps_lock",
    "configure_charge_limit",
    "configure_gimp_scroll_sensitivity",
    "configure_linearmouse_preferences",
    "configure_menu_bar",
    "configure_menu_bar_icons",
    "configure_mission_control",
    "configure_monitor_color_profile",
    "configure_nixos_hub",
    "configure_nixos_root_symlinks",
    "configure_ssh_access",
    "configure_symlink_farm",
    "configure_utm_preferences",
    "configure_xcode_select",
    "converge_toolchain_links",
    "disable_spotlight",
    "ensure_camilladsp_log_dir",
    "ensure_local_install_dirs",
    "ensure_nucleus_roots",
    "launch_editors",
    "launch_nixos_nvim",
    "provision_homebrew_gcc16",
    "provision_log_tree",
    "provision_nixos_log_tree",
    "remove_command_line_tools",
    "run",
    "verify_nixos_services",
    "verify_services",
)

"""The label every hook error line carries."""
_COMMAND = "apply"

"""The identity the SSH access result lines carry."""
SSH = Identity("ssh", "ssh")

"""The console device whose owner is the logged-in macOS user."""
_CONSOLE_DEVICE = "/dev/console"

"""The user name that means no console session is attached."""
_ROOT_USER = "root"

"""The environment variable that names the activation target user."""
_USERNAME_ENV = "NUCLEUS_USERNAME"

"""The ``/usr/local`` directories the source-built ntfs-3g build consumes."""
_LOCAL_INSTALL_DIRS = (Path("/usr/local/include"), Path("/usr/local/lib"))

"""The binary the macOS activation switches the active developer directory with."""
_XCODE_SELECT = "/usr/bin/xcode-select"

"""The Homebrew binary directory the gcc-16 compiler shim lands in."""
_HOMEBREW_BIN = Path("/opt/homebrew/bin")

"""The compiler shim name Homebrew's compiler selection locates."""
_GCC16_NAME = "gcc-16"

"""The tool that removes the restrictive SSH group."""
_DSEDITGROUP = "/usr/sbin/dseditgroup"

"""The exit status dseditgroup returns when the target group is absent.

# ref: /usr/sbin/dseditgroup on macOS 27.3.1 -- a missing group exits 64, whether
# the read or the delete operation asked for it
"""
_DSEDITGROUP_ABSENT_STATUS = 64

"""The exact stderr text dseditgroup prints when the target group is absent.

# ref: /usr/sbin/dseditgroup on macOS 27.3.1 -- a host whose directory node does
# not resolve reports ``getNodeRef failed to obtain a node reference`` instead, so
# this text names the node-resolving host the absent check was written against
"""
_DSEDITGROUP_ABSENT_DIAGNOSTIC = "Group not found."

"""The SSH access group whose absence lets every user connect."""
_SSH_ACCESS_GROUP = "com.apple.access_ssh"

"""The message configure_ssh_access prints after removing the SSH group."""
_SSH_REMOVED = "removed com.apple.access_ssh group, all users can now connect via SSH."

"""The stderr message configure_ssh_access prints when the SSH group is absent."""
_SSH_ABSENT = "com.apple.access_ssh group does not exist, already allowing all users."

"""The macOS defaults binary the monitor color profile step invokes."""
_DEFAULTS = "/usr/bin/defaults"

"""The ColorSync device cache plist guarding the defaults delete."""
_COLOR_SYNC_PLIST = Path("/Library/Preferences/com.apple.ColorSync.DeviceCache.plist")

"""The ColorSync device cache domain the defaults delete removes."""
_COLOR_SYNC_DOMAIN = "/Library/Preferences/com.apple.ColorSync.DeviceCache"

"""The keys only the NixOS activation paths document carries."""
_NIXOS_PATH_KEYS = frozenset(
    {"userLogDir", "userHome", "username", "userGroup", "nvimProfileDir"}
)


@dataclass(frozen=True, slots=True)
class ActivationPaths:
    """The paths and values the activation hooks read from JSON."""

    system_log_dir: Path
    """The SYSTEM log root."""

    system_log_dirs: tuple[str, ...]
    """The SYSTEM log subdirectories the services declare."""

    user_log_dirs: tuple[str, ...]
    """The USER log subdirectories, including replica-sync log dirs."""

    chown_log_dirs: tuple[str, ...]
    """The SYSTEM log subdirectories chowned to the console user."""

    user_log_dir_suffix: str | None = None
    """The macOS USER log root relative to the user's home, as declared."""

    apple_sdk_enhanced: Path | None = None
    """The macOS enhanced apple-sdk root xcode-select switches to."""

    toolchain_link_dir: Path | None = None
    """The macOS directory holding the stable toolchain links."""

    toolchain_targets_json: str | None = None
    """The macOS JSON object mapping each toolchain link name to its target."""

    symlink_farm_entries: tuple[tuple[str, str], ...] | None = None
    """The macOS ``(name, target)`` entries the ``/usr/local/bin`` farm installs."""

    command_line_tools_log: Path | None = None
    """The macOS log file the Command Line Tools removal records in."""

    symlink_farm_log: Path | None = None
    """The macOS log file the symlink farm records its writes in."""

    user_log_dir: Path | None = None
    """The NixOS absolute USER log root."""

    user_home: Path | None = None
    """The NixOS managed user's home directory."""

    username: str | None = None
    """The NixOS managed user's name."""

    user_group: str | None = None
    """The NixOS managed user's primary group."""

    nvim_profile_dir: Path | None = None
    """The NixOS home-manager profile directory holding ``bin/nvim``."""


"""One activation step: it returns 0 on success or its non-zero exit code."""
type Step = Callable[[ActivationPaths], int]


def run(hook: str, paths: Path, *, label: str = stages.ACTIVATION.name) -> int:
    """Run ``hook``'s steps in order, stopping at the first non-zero exit code.

    ``paths`` is the JSON document the activation trampoline passed. Each step
    reports its name through ``label`` before it runs. An unknown hook is a hard
    error naming the hook and the known hooks, never a silent success.
    """
    steps = _HOOKS.get(hook)
    if steps is None:
        known = ", ".join(sorted(_HOOKS))
        _error(f"unknown activation hook '{hook}', known: {known}")
        return 1
    try:
        resolved = _read_paths(paths, hook)
    except (OSError, TypeError, ValueError) as error:
        _error(f"cannot read activation paths {paths}: {error}")
        return 1
    _export_username(resolved)
    for name in steps:
        macos_support.say(label, _display_name(name))
        step = _STEPS[name]
        try:
            code = step(resolved)
        except OSError as error:
            _error(f"activation step '{_display_name(name)}' failed: {error}")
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


def _export_username(paths: ActivationPaths) -> None:
    """Export the activation target user for steps that resolve user state."""
    if paths.username is not None and paths.username != "":
        os.environ[_USERNAME_ENV] = paths.username
        return
    resolved = _console_user_home()
    if resolved is None:
        return
    user, _home = resolved
    if user not in ("", _ROOT_USER):
        os.environ[_USERNAME_ENV] = user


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

    This is the behaviour of ``nucleus logs provision-tree`` with the values the
    Nix text passed. WHY imperative: Home Manager orders activation
    alphabetically, not by dependency, so this must run after the root symlinks
    resolve.
    """
    log_tree = tree.Tree(
        system_root=paths.system_log_dir,
        system_subdirs=paths.system_log_dirs,
        user_subdirs=paths.user_log_dirs,
        chown_subdirs=paths.chown_log_dirs,
        user_root=_required(paths.user_log_dir_suffix, "userLogDirSuffix"),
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


def configure_xcode_select(
    paths: ActivationPaths,
    *,
    report: stream.Report | None = None,
    stage: str = "post-apply",
    progress: Progress | None = None,
) -> int:
    """Select the enhanced apple-sdk as the active developer directory.

    WHY before nix-darwin homebrew: brew bundle validates the selected
    developer dir (Xcode >= 27.0 on macOS 27), so the versioned
    apple-sdk-enhanced shim must be selected before homebrew activation runs.
    """
    sdk = _required(paths.apple_sdk_enhanced, "appleSdkEnhanced")
    completed = stream.run(
        (_XCODE_SELECT, "--switch", str(sdk)),
        display=stream.Display.LIVE,
        label=stages.ACTIVATION.name,
        env=sudo.with_noninteractive_env({}),
        check=False,
        report=report,
        stage=stage,
        progress=progress,
    )
    return completed.returncode


def converge_toolchain_links(paths: ActivationPaths) -> int:
    """Converge the stable SYSTEM-root toolchain links to this generation.

    This is the behaviour of ``nucleus utils configs converge-toolchain-links``
    with the link dir and targets JSON the Nix text passed. WHY before
    nix-darwin homebrew: brew bundle aborts activation on failure, so a
    postActivation-only pass can leave the stable apple-sdk link
    (DEVELOPER_DIR/SDKROOT) behind the newly selected xcode-select dev dir.
    Converging here keeps them consistent for bundle-time consumers and on
    rerun recovery without masking brew/homebrew failures; the command is
    idempotent and exits non-zero on real conflicts, and postActivation
    convergence remains the end-state pass.
    """
    link_dir = _required(paths.toolchain_link_dir, "toolchainLinkDir")
    targets_json = _required(paths.toolchain_targets_json, "toolchainTargetsJson")
    return configs.run(
        Parsed(
            command=("converge-toolchain-links",),
            values={
                "link-dir": str(link_dir),
                "targets-json": targets_json,
            },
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
    target = (
        _required(paths.apple_sdk_enhanced, "appleSdkEnhanced") / "usr" / "bin" / "gcc"
    )
    fs.ensure_dir(_HOMEBREW_BIN)
    if link.exists() and not link.is_symlink():
        paint = output.palette_for(sys.stderr, sys.stderr)
        output.write_line(
            sys.stderr,
            output.format_message(
                stages.ACTIVATION.name,
                f"refusing to replace non-symlink {link}, "
                f"expected Homebrew-locatable gcc-16 symlink to {target}",
                paint=paint,
            )
            + "\n",
        )
        return 1
    if link.is_symlink():
        if link.readlink() == target:
            return 0
        link.unlink()
    link.symlink_to(target)
    return 0


def _run_macos(step: Callable[[Sequence[str]], int], argv: Sequence[str] = ()) -> int:
    """Run one in-process macOS step through the package's error boundary."""
    return macos_support.entry(step, argv)


def remove_command_line_tools(paths: ActivationPaths) -> int:
    """Remove Apple's Command Line Tools tree, logging to the Nix path."""
    log = _required(paths.command_line_tools_log, "commandLineToolsLog")
    return _run_macos(remove_command_line_tools_module.run, (str(log),))


def configure_symlink_farm(paths: ActivationPaths) -> int:
    """Converge the ``/usr/local/bin`` symlink farm to the Nix tool list."""
    entries = " ".join(
        f"{target}->{name}"
        for name, target in _required(paths.symlink_farm_entries, "symlinkFarmEntries")
    )
    log = _required(paths.symlink_farm_log, "symlinkFarmLog")
    return _run_macos(symlink_farm.run, (entries, str(log)))


def configure_battery_policy(_paths: ActivationPaths) -> int:
    """Apply every supported ``pmset`` key per power source."""
    return _run_macos(configure_battery_policy_module.run)


def configure_charge_limit(_paths: ActivationPaths) -> int:
    """Converge the battery charge limit for the console user."""
    return _run_macos(charge_limit.run)


def configure_menu_bar_icons(_paths: ActivationPaths) -> int:
    """Converge per-app menu-bar icon visibility from the app registry."""
    return _run_macos(menu_bar.run)


def configure_menu_bar(_paths: ActivationPaths) -> int:
    """Hide the default menu bar items in the console session."""
    return _run_macos(configure_menu_bar_module.run)


def configure_ssh_access(
    _paths: ActivationPaths,
    *,
    report: stream.Report | None = None,
    stage: str = "post-apply",
    progress: Progress | None = None,
) -> int:
    """Delete the SSH access group so sshd allows every user.

    WHY the narrow absent check: only the verified absent-group result counts
    as success; every other non-zero result forwards its stderr and propagates
    its status so permission and node failures are not masked as absence.
    """
    completed = stream.run(
        (_DSEDITGROUP, "-o", "delete", "-q", _SSH_ACCESS_GROUP),
        display=stream.Display.LIVE,
        label=stages.ACTIVATION.name,
        env=sudo.with_noninteractive_env({}),
        check=False,
        report=report,
        stage=stage,
        progress=progress,
    )
    if completed.returncode == 0:
        output.emit(
            SSH.name,
            _SSH_REMOVED,
            palette=output.palette(),
            stdout=sys.stdout,
            stderr=sys.stderr,
        )
        return 0
    if (
        completed.returncode == _DSEDITGROUP_ABSENT_STATUS
        and completed.stdout == ""
        and completed.stderr.rstrip() == _DSEDITGROUP_ABSENT_DIAGNOSTIC
    ):
        # WHY not output.emit: the absent line is an unlevelled stderr line and
        # emit sends every unlevelled line to stdout.
        paint = output.palette_for(sys.stderr, sys.stderr)
        output.write_line(
            sys.stderr,
            output.format_message(SSH.name, _SSH_ABSENT, paint=paint) + "\n",
        )
        return 0
    return completed.returncode


def configure_app_autostart(_paths: ActivationPaths) -> int:
    """Converge GUI app auto-start from the app registry."""
    return _run_macos(app_autostart.run)


def configure_linearmouse_preferences(_paths: ActivationPaths) -> int:
    """Disable LinearMouse update checks inside the console session."""
    return _run_macos(set_linearmouse_prefs.run)


def configure_utm_preferences(_paths: ActivationPaths) -> int:
    """Write the declared UTM preferences into the console user's domain."""
    return _run_macos(set_utm_prefs.run)


def configure_gimp_scroll_sensitivity(_paths: ActivationPaths) -> int:
    """Converge the GIMP scroll-sensitivity setting for the console user."""
    return _run_macos(configure_gimp_scroll_sensitivity_module.run)


def configure_mission_control(_paths: ActivationPaths) -> int:
    """Enable Mission Control spans-displays for the console session."""
    return _run_macos(configure_mission_control_module.run)


def configure_caps_lock(_paths: ActivationPaths) -> int:
    """Apply the declared Caps Lock RomanSwitch state to the console user."""
    return _run_macos(configure_caps_lock_module.run, ("0",))


def configure_monitor_color_profile(
    _paths: ActivationPaths,
    *,
    report: stream.Report | None = None,
    stage: str = "post-apply",
    progress: Progress | None = None,
) -> int:
    """Delete the ColorSync device cache when its plist exists.

    WHY the guard: ``defaults delete`` on a missing domain prints a noisy
    "Domain not found" that is neither a real failure nor actionable.
    """
    if not _COLOR_SYNC_PLIST.is_file():
        return 0
    completed = stream.run(
        (_DEFAULTS, "delete", _COLOR_SYNC_DOMAIN),
        display=stream.Display.LIVE,
        label=stages.ACTIVATION.name,
        env=sudo.with_noninteractive_env({}),
        check=False,
        report=report,
        stage=stage,
        progress=progress,
    )
    return completed.returncode


def clear_finder_cache(_paths: ActivationPaths) -> int:
    """Remove the console user's Finder saved state when present."""
    return _run_macos(clear_finder_cache_module.run)


def disable_spotlight(_paths: ActivationPaths) -> int:
    """Disable Spotlight hotkeys and indexing and remove the stale cache."""
    return _run_macos(disable_spotlight_module.run)


def launch_editors(_paths: ActivationPaths) -> int:
    """Point the shared nvim link at the console user's nvim.

    WHY the empty string: it triggers runtime resolution of the console user's
    profile inside the editors verb.
    """
    return editors.run(Parsed(command=("launch-nvim",), values={"path": ""}))


def ensure_camilladsp_log_dir(_paths: ActivationPaths) -> int:
    """Create the console user's CamillaDSP log directory when a user is attached."""
    resolved = _console_user_home()
    if resolved is None:
        return 0
    user, home_dir = resolved
    if user in ("", _ROOT_USER) or not home_dir:
        return 0
    fs.ensure_dir(
        Path(home_dir)
        / "Library"
        / "Application Support"
        / "nucleus"
        / "logs"
        / "camilladsp"
    )
    return 0


def verify_services(_paths: ActivationPaths) -> int:
    """Verify the services and never fail activation when any is inactive.

    WHY no extra line: ``nucleus svc verify`` already names every inactive
    service and the command to inspect its log.
    """
    _discard_verify_status()
    return 0


def launch_nixos_nvim(paths: ActivationPaths) -> int:
    """Point ``/etc/nucleus/bin/nvim`` at the NixOS home-manager profile nvim.

    WHY the profile directory: vscode-neovim does not expand ``~`` or a user
    home, and the home-manager profile path comes from Nix so no username is
    hardcoded (matching useUserPackages = true).
    """
    profile = _required(paths.nvim_profile_dir, "nvimProfileDir")
    return editors.run(
        Parsed(
            command=("launch-nvim",),
            values={"path": str(profile / "bin" / "nvim")},
        )
    )


def configure_nixos_root_symlinks(paths: ActivationPaths) -> int:
    """Create the NixOS conventional directories and root-to-conventional links.

    WHY before the log-dirs step: ``mkdir -p <root>/logs`` must resolve through
    the symlink into the physical target (e.g. /var/log/nucleus).
    """
    roots.create_user_roots(
        Host.LINUX,
        _required(paths.user_home, "userHome"),
        _required(paths.username, "username"),
    )
    return 0


def configure_nixos_hub(paths: ActivationPaths) -> int:
    """Create the NixOS managed user's ``~/.nucleus`` hub."""
    roots.create_hub(
        Host.LINUX,
        _required(paths.user_home, "userHome"),
        _required(paths.username, "username"),
    )
    return 0


def provision_nixos_log_tree(paths: ActivationPaths) -> int:
    """Create the NixOS SYSTEM and USER log directories and chown the user tree.

    WHY imperative: activation order is alphabetical, not dependency-based, so
    this must run after the root symlinks resolve. systemd ``LogsDirectory`` and
    ``StateDirectory`` create the wrong paths and cannot make nested
    subdirectories like ``nucleus/logs/<subdir>``.
    """
    owner = (
        f"{_required(paths.username, 'username')}:"
        f"{_required(paths.user_group, 'userGroup')}"
    )
    log_tree = tree.Tree(
        system_root=paths.system_log_dir,
        system_subdirs=paths.system_log_dirs,
        user_subdirs=paths.user_log_dirs,
        chown_subdirs=paths.chown_log_dirs,
        user_root=str(_required(paths.user_log_dir, "userLogDir")),
        user_home=str(_required(paths.user_home, "userHome")),
        owner=owner,
    )
    try:
        tree.provision(log_tree)
    except LogsError as error:
        if not error.reported:
            logs_console.error_line(str(error))
        return error.code
    return 0


def verify_nixos_services(_paths: ActivationPaths) -> int:
    """Verify services and never fail NixOS activation when inactive."""
    _discard_verify_status()
    return 0


def _discard_verify_status() -> None:
    """Run ``nucleus svc verify``, discarding its status because activation continues."""
    svc_cli.main(Invocation("svc", ("verify",), frozenset(), {}))


"""The step functions keyed by the name the hook table lists."""
_STEPS: Mapping[str, Step] = MappingProxyType(
    {
        "ensure_local_install_dirs": ensure_local_install_dirs,
        "ensure_nucleus_roots": ensure_nucleus_roots,
        "provision_log_tree": provision_log_tree,
        "configure_xcode_select": configure_xcode_select,
        "converge_toolchain_links": converge_toolchain_links,
        "provision_homebrew_gcc16": provision_homebrew_gcc16,
        "remove_command_line_tools": remove_command_line_tools,
        "configure_symlink_farm": configure_symlink_farm,
        "configure_battery_policy": configure_battery_policy,
        "configure_charge_limit": configure_charge_limit,
        "configure_menu_bar_icons": configure_menu_bar_icons,
        "configure_menu_bar": configure_menu_bar,
        "configure_ssh_access": configure_ssh_access,
        "configure_app_autostart": configure_app_autostart,
        "configure_linearmouse_preferences": configure_linearmouse_preferences,
        "configure_utm_preferences": configure_utm_preferences,
        "configure_gimp_scroll_sensitivity": configure_gimp_scroll_sensitivity,
        "configure_mission_control": configure_mission_control,
        "configure_caps_lock": configure_caps_lock,
        "configure_monitor_color_profile": configure_monitor_color_profile,
        "clear_finder_cache": clear_finder_cache,
        "disable_spotlight": disable_spotlight,
        "launch_editors": launch_editors,
        "ensure_camilladsp_log_dir": ensure_camilladsp_log_dir,
        "verify_services": verify_services,
        "launch_nixos_nvim": launch_nixos_nvim,
        "configure_nixos_root_symlinks": configure_nixos_root_symlinks,
        "configure_nixos_hub": configure_nixos_hub,
        "provision_nixos_log_tree": provision_nixos_log_tree,
        "verify_nixos_services": verify_nixos_services,
    }
)

"""The lower-case display name each step prints under the activation label.

WHY a table: the hook table keys steps by snake_case callable names, and an
announcement prints the display name a reader recognises, never the Python key.
"""
_STEP_NAMES: Mapping[str, str] = MappingProxyType(
    {
        "ensure_local_install_dirs": "ensure local install dirs",
        "ensure_nucleus_roots": "ensure nucleus roots",
        "provision_log_tree": "provision log tree",
        "configure_xcode_select": "configure xcode select",
        "converge_toolchain_links": "converge toolchain links",
        "provision_homebrew_gcc16": "provision homebrew gcc16",
        "remove_command_line_tools": "remove command line tools",
        "configure_symlink_farm": "configure symlink farm",
        "configure_battery_policy": "configure battery policy",
        "configure_charge_limit": "configure charge limit",
        "configure_menu_bar_icons": "configure menu bar icons",
        "configure_menu_bar": "configure menu bar",
        "configure_ssh_access": "configure ssh access",
        "configure_app_autostart": "configure app autostart",
        "configure_linearmouse_preferences": "configure linearmouse preferences",
        "configure_utm_preferences": "configure utm preferences",
        "configure_gimp_scroll_sensitivity": "configure gimp scroll sensitivity",
        "configure_mission_control": "configure mission control",
        "configure_caps_lock": "configure caps lock",
        "configure_monitor_color_profile": "configure monitor color profile",
        "clear_finder_cache": "clear finder cache",
        "disable_spotlight": "disable spotlight",
        "launch_editors": "launch editors",
        "ensure_camilladsp_log_dir": "ensure camilladsp log dir",
        "verify_services": "verify services",
        "launch_nixos_nvim": "launch nixos nvim",
        "configure_nixos_root_symlinks": "configure nixos root symlinks",
        "configure_nixos_hub": "configure nixos hub",
        "provision_nixos_log_tree": "provision nixos log tree",
        "verify_nixos_services": "verify nixos services",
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
        ),
        "postActivation": (
            "remove_command_line_tools",
            "configure_xcode_select",
            "configure_symlink_farm",
            "configure_battery_policy",
            "configure_charge_limit",
            "configure_menu_bar_icons",
            "configure_menu_bar",
            "configure_ssh_access",
            "configure_app_autostart",
            "configure_linearmouse_preferences",
            "configure_utm_preferences",
            "configure_gimp_scroll_sensitivity",
            "configure_mission_control",
            "configure_caps_lock",
            "configure_monitor_color_profile",
            "clear_finder_cache",
            "disable_spotlight",
            "launch_editors",
            "ensure_camilladsp_log_dir",
            "verify_services",
        ),
        "nixosLaunchNvim": ("launch_nixos_nvim",),
        "nixosNucleusRootSymlinks": (
            "configure_nixos_root_symlinks",
            "configure_nixos_hub",
        ),
        "nixosEnsureLogDirs": ("provision_nixos_log_tree",),
        "nixosVerifyNucleusServices": ("verify_nixos_services",),
    }
)


def _display_name(name: str) -> str:
    """Return the lower-case display name ``name`` announces with."""
    known = _STEP_NAMES.get(name)
    if known is not None:
        return known
    return name.replace("_", " ")


def _read_paths(path: Path, hook: str | None = None) -> ActivationPaths:
    """Parse the activation paths document at ``path`` into typed fields.

    A hook named ``nixos*`` reads the NixOS document keys; every other hook
    reads the macOS document keys. When ``hook`` is omitted, the keys present in
    the document select the shape.

    Raises:
        OSError: When the document cannot be read.
        TypeError: When the document or one of its fields has the wrong type.
        ValueError: When the document omits a key or a field has the wrong length.
    """
    document = jsonio.read(path)
    if not isinstance(document, Mapping):
        raise TypeError(f"{path}: expected a JSON object")
    # WHY the cast: narrowing `JSON`'s `Mapping` member drops its type arguments.
    fields = cast("Mapping[str, JSON]", document)
    nixos = (
        hook.startswith("nixos")
        if hook is not None
        else any(key in fields for key in _NIXOS_PATH_KEYS)
    )
    if nixos:
        return ActivationPaths(
            system_log_dir=_path(fields, "systemLogDir"),
            system_log_dirs=_strings(fields, "systemLogDirs"),
            user_log_dirs=_strings(fields, "userLogDirs"),
            chown_log_dirs=_strings(fields, "chownLogDirs"),
            user_log_dir=_path(fields, "userLogDir"),
            user_home=_path(fields, "userHome"),
            username=_string(fields, "username"),
            user_group=_string(fields, "userGroup"),
            nvim_profile_dir=_path(fields, "nvimProfileDir"),
        )
    return ActivationPaths(
        system_log_dir=_path(fields, "systemLogDir"),
        system_log_dirs=_strings(fields, "systemLogDirs"),
        user_log_dirs=_strings(fields, "userLogDirs"),
        chown_log_dirs=_strings(fields, "chownLogDirs"),
        user_log_dir_suffix=_string(fields, "userLogDirSuffix"),
        apple_sdk_enhanced=_path(fields, "appleSdkEnhanced"),
        toolchain_link_dir=_path(fields, "toolchainLinkDir"),
        toolchain_targets_json=_string(fields, "toolchainTargetsJson"),
        symlink_farm_entries=_pairs(fields, "symlinkFarmEntries"),
        command_line_tools_log=_path(fields, "commandLineToolsLog"),
        symlink_farm_log=_path(fields, "symlinkFarmLog"),
    )


def _field(fields: Mapping[str, JSON], key: str) -> JSON:
    """Return ``fields[key]``, raising when the document omits the key."""
    if key not in fields:
        raise ValueError(f"missing key '{key}'")
    return fields[key]


def _required[T](value: T | None, key: str) -> T:
    """Return ``value``, raising when the activation paths omit ``key``."""
    if value is None:
        raise ValueError(f"missing key '{key}'")
    return value


def _string(fields: Mapping[str, JSON], key: str) -> str:
    """Return the string value of ``key``, raising when it is not a string."""
    value = _field(fields, key)
    if not isinstance(value, str):
        raise TypeError(f"'{key}' must be a string")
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
        raise TypeError(f"'{key}' must be an array of strings")
    items: list[str] = []
    for item in value:
        if not isinstance(item, str):
            raise TypeError(f"'{key}' must be an array of strings")
        items.append(item)
    return tuple(items)


def _pairs(fields: Mapping[str, JSON], key: str) -> tuple[tuple[str, str], ...]:
    """Return the array of two-string arrays value of ``key``."""
    value = _field(fields, key)
    if not isinstance(value, list):
        raise TypeError(f"'{key}' must be an array of [name, target] pairs")
    pairs: list[tuple[str, str]] = []
    for item in value:
        if not isinstance(item, list) or len(item) != 2:
            raise ValueError(f"'{key}' must be an array of [name, target] pairs")
        name, target = item
        if not isinstance(name, str) or not isinstance(target, str):
            raise TypeError(f"'{key}' must be an array of [name, target] pairs")
        pairs.append((name, target))
    return tuple(pairs)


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
