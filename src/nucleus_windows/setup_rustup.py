"""The declarative rustup toolchain set, converged on Windows.

``setup_rustup`` installs the declared
channels, removes every installed toolchain whose channel is not declared, pins
the global default to ``none``, and symlinks the cargo config into the repository
overlay.

Requires rustup on ``PATH``; WinGet DSC's ``Rustlang.Rustup`` installs it first.
A failed step reports on stderr and returns, leaving the steps behind it unrun.
"""

import os
import re
import shutil
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import cast

from nucleus.core import fs, jsonio, output, process, stream
from nucleus.core.jsonio import JSON
from nucleus.core.output import Level
from nucleus_windows.config_deploy import Deployment, deploy_user_writable_symlink
from nucleus_windows.managed_paths import managed_bin_dir

"""Public API of this module."""
__all__ = ("setup_rustup",)

"""The command label every rustup line carries."""
_COMMAND = "rustup"

"""The command label the missing-rustup report carries."""
_PROBE_COMMAND = "Invoke-RustupSetup"

"""The declared toolchain channels: add a name to install it, remove it to zap it."""
_DESIRED_CHANNELS = ("stable",)

"""The declared channels casefolded for case-insensitive membership tests."""
_DESIRED_CHANNELS_FOLDED = frozenset(
    channel.casefold() for channel in _DESIRED_CHANNELS
)

"""The consolidated lockfile, relative to the repository root."""
_LOCKFILE = Path("src") / "lockfiles" / "lockfile.json"

"""The lockfile key holding the channel pins."""
_LOCKFILE_KEY = "rustup"

"""The rustup name, from which the spawnable program file is derived."""
_RUSTUP = "rustup"

"""The command label the cargo config line carries."""
_CARGO_COMMAND = "cargo"

"""The user overlay config the symlink deploys, relative to the cargo overlay entry."""
_CARGO_CONFIG = "config.toml"

"""A nightly pin carrying an archive date, the only pin an installed name can match."""
_NIGHTLY_ARCHIVE_PIN = re.compile(r"^nightly-\d{4}-\d{2}-\d{2}$", re.IGNORECASE)

"""A nightly pin as an installable channel spec, with or without its archive date."""
_NIGHTLY_CHANNEL_SPEC = re.compile(r"^nightly(-\d{4}-\d{2}-\d{2})?$", re.IGNORECASE)


def setup_rustup(
    *,
    user: str | None = None,
    repo_root: Path | None = None,
    report: stream.Report | None = None,
    stage: str = "rebuild",
) -> None:
    """Converge the rustup toolchain set declaratively, installing and zapping.

    ``repo_root`` locates ``src/lockfiles/lockfile.json`` and the ``src/users/``
    overlay; a blank one resolves the checkout this module ships in. ``user``
    selects the overlay, and a blank one means ``%USERNAME%``.

    Only the declared channels survive: a toolchain whose channel is undeclared
    is removed, and so is one whose nightly pin carries an archive date the
    installed name does not. stable and beta pins are tracking metadata, never
    removal or install arguments.
    """
    account = user.strip() if bool(user) else ""
    if not account:
        account = os.environ.get("USERNAME", "")
    root = _repository_root(repo_root)
    pins = _rustup_pins(root)

    rustup = shutil.which(process.executable(_RUSTUP))
    if not bool(rustup):
        _emit(
            _PROBE_COMMAND,
            "rustup not found on PATH; ensure Rustlang.Rustup was installed by "
            "WinGet DSC before calling this function",
            Level.ERROR,
        )
        return

    _add_cargo_bin_to_path()

    installed = _installed_toolchains(rustup, report=report, stage=stage)
    to_remove = _toolchains_to_remove(installed, pins)
    to_install = _channels_to_install(installed)

    for toolchain in to_remove:
        _emit(_COMMAND, f"removing toolchain '{toolchain}'", None)
        completed = stream.run(
            (rustup, "toolchain", "remove", toolchain),
            display=stream.Display.LIVE,
            label=_COMMAND,
            check=False,
            report=report,
            stage=stage,
        )
        if not completed.ok:
            _emit(
                _COMMAND,
                f"'rustup toolchain remove {toolchain}' failed "
                f"(exit {completed.returncode})",
                Level.ERROR,
            )
            return
        _emit(_COMMAND, f"'{toolchain}' removed", None)

    for channel in to_install:
        spec = _channel_spec(channel, pins)
        _emit(_COMMAND, f"installing toolchain '{spec}'", None)
        completed = stream.run(
            (rustup, "toolchain", "install", spec),
            display=stream.Display.LIVE,
            label=_COMMAND,
            check=False,
            report=report,
            stage=stage,
        )
        if not completed.ok:
            _emit(
                _COMMAND,
                f"'rustup toolchain install {spec}' failed "
                f"(exit {completed.returncode})",
                Level.ERROR,
            )
            return
        _emit(_COMMAND, f"'{spec}' installed", None)

    if not to_remove and not to_install:
        _emit(_COMMAND, "all managed toolchains already converged — skipping", None)

    # WHY no default channel: a global default silently masks a missing
    # per-project rust-toolchain.toml and makes the effective compiler opaque.
    _emit(_COMMAND, "setting global default toolchain to none", None)
    completed = stream.run(
        (rustup, "default", "none"),
        display=stream.Display.LIVE,
        label=_COMMAND,
        check=False,
        report=report,
        stage=stage,
    )
    if not completed.ok:
        _emit(
            _COMMAND,
            f"'rustup default none' failed (exit {completed.returncode})",
            Level.ERROR,
        )
        return
    _emit(_COMMAND, "global default toolchain set to none", None)

    deployment = _link_cargo_config(account, root)
    _emit(
        _CARGO_COMMAND,
        deployment.message.removeprefix(f"{_CARGO_COMMAND}: "),
        None,
    )


def _repository_root(repo_root: Path | None) -> Path:
    """Return the absolute repository root ``repo_root`` names, or the checkout's own.

    The checkout root sits two directories above ``src/nucleus_windows``.
    ``abspath`` normalizes ``repo_root`` without following a symlink.
    """
    if repo_root is not None:
        return Path(os.path.abspath(repo_root))
    return Path(__file__).resolve().parents[2]


def _rustup_pins(repo_root: Path) -> dict[str, str]:
    """Return the channel pins under ``rustup`` in the repository lockfile.

    An absent lockfile answers no pins, and an entry that is not a string is not
    a pin. A malformed lockfile raises.
    """
    lockfile_path = repo_root / _LOCKFILE
    if not lockfile_path.is_file():
        return {}
    document = jsonio.read(lockfile_path)
    if not isinstance(document, Mapping):
        return {}
    section = cast("Mapping[str, JSON]", document).get(_LOCKFILE_KEY)
    if not isinstance(section, Mapping):
        return {}
    pins = cast("Mapping[str, JSON]", section)
    return {name: pin for name, pin in pins.items() if isinstance(pin, str)}


def _installed_toolchains(
    rustup: str, *, report: stream.Report | None = None, stage: str = "rebuild"
) -> tuple[str, ...]:
    """Return the toolchain names ``rustup toolchain list`` reports.

    Both streams contribute and the exit status is ignored. The active toolchain
    carries a ``(default)`` suffix, so only the first token of each non-blank line
    is a name.
    """
    completed = stream.run(
        (rustup, "toolchain", "list"),
        display=stream.Display.LIVE,
        label=_COMMAND,
        out=sys.stderr,
        err=sys.stderr,
        check=False,
        report=report,
        stage=stage,
    )
    names: list[str] = []
    for line in (completed.stdout + completed.stderr).splitlines():
        tokens = line.split()
        if tokens:
            names.append(tokens[0])
    return tuple(names)


def _toolchains_to_remove(
    toolchains: Sequence[str], pins: Mapping[str, str]
) -> tuple[str, ...]:
    """Return the installed toolchains the declared set does not want.

    A channel that is not declared goes. A declared channel goes only when its
    pin carries a nightly archive date the installed name does not, since a
    stable or beta pin is tracked without ever being matched by version.
    """
    removals: list[str] = []
    for toolchain in toolchains:
        channel = _channel(toolchain)
        if channel.casefold() not in _DESIRED_CHANNELS_FOLDED:
            removals.append(toolchain)
            continue
        pin = _pin(pins, channel)
        if (
            pin is not None
            and _NIGHTLY_ARCHIVE_PIN.match(pin)
            and re.search(re.escape(pin), toolchain, re.IGNORECASE) is None
        ):
            removals.append(toolchain)
    return tuple(removals)


def _channels_to_install(toolchains: Sequence[str]) -> tuple[str, ...]:
    """Return the declared channels no installed toolchain already covers."""
    installed = {_channel(toolchain).casefold() for toolchain in toolchains}
    return tuple(
        channel for channel in _DESIRED_CHANNELS if channel.casefold() not in installed
    )


def _channel(toolchain: str) -> str:
    """Return the channel of ``toolchain``: its part before the first dash.

    A version-named toolchain keeps its version, so ``1.75.0-x86_64-pc-windows``
    belongs to the channel ``1.75.0``, which no declared channel covers.
    """
    return toolchain.split("-")[0]


def _channel_spec(channel: str, pins: Mapping[str, str]) -> str:
    """Return the spec ``rustup toolchain install`` receives for ``channel``.

    Only a nightly pin is a spec, and it is used verbatim, because only nightly
    has the ``-YYYY-MM-DD`` archive suffix. stable and beta install by name.
    """
    pin = _pin(pins, channel)
    if pin is not None and _NIGHTLY_CHANNEL_SPEC.match(pin):
        return pin
    return channel


def _pin(pins: Mapping[str, str], channel: str) -> str | None:
    """Return the pin ``pins`` holds for ``channel``, matched case-insensitively.

    WHY case-insensitive: channel names compare case-insensitively, so
    ``Stable`` finds the ``stable`` pin.
    """
    folded = channel.casefold()
    for name, pin in pins.items():
        if name.casefold() == folded:
            return pin
    return None


def _add_cargo_bin_to_path() -> None:
    """Add ``<user profile>\\.cargo\\bin`` to this session's ``PATH`` once.

    WHY appended: the directory is appended rather than prepended. Cargo
    binaries, including the ``cargo uninstall`` that cargo-binstall provisioning
    needs, resolve in this session once the directory is on ``PATH``.
    """
    cargo_bin_dir = managed_bin_dir(_CARGO_COMMAND, os.environ)
    current = os.environ.get("PATH", "")
    if cargo_bin_dir.casefold() in current.casefold():
        return
    os.environ["PATH"] = f"{current}{os.pathsep}{cargo_bin_dir}"


def _link_cargo_config(account: str, repo_root: Path) -> Deployment:
    """Point ``<user profile>\\.cargo\\config.toml`` at the repository overlay file.

    The writable symlink is the deployment priority's first choice, so cargo
    writes straight back into the checkout, mirroring the POSIX deployment of
    ``cargo/config.toml``.
    """
    # WHY: creating the profile cargo directory and the symlink into it is the
    # one Windows-only side effect of this module -- the POSIX activation
    # deploys the file from Nix instead -- so both stay behind this function.
    cargo_config_dir = Path(os.environ.get("USERPROFILE", "")) / f".{_CARGO_COMMAND}"
    fs.ensure_dir(cargo_config_dir)
    return deploy_user_writable_symlink(
        _CARGO_COMMAND,
        account,
        _CARGO_COMMAND,
        _CARGO_CONFIG,
        repo_root,
        cargo_config_dir / _CARGO_CONFIG,
    )


def _emit(command: str, message: str, level: Level | None) -> None:
    """Write one console line for ``command`` at ``level``."""
    output.emit(
        command,
        message,
        level=level,
        palette=output.palette(),
        stdout=sys.stdout,
        stderr=sys.stderr,
    )
