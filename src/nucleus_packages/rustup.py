"""Initialising the rustup toolchain cargo-binstall compiles with."""

import os
import sys
from collections.abc import Mapping
from pathlib import Path

from nucleus.core import cli as core_cli
from nucleus.core import stream
from nucleus.core.cli import Parsed
from nucleus.core.jsonio import JSON
from nucleus_packages import console, locks, tools
from nucleus_packages.spec import usage_error

"""Public API of this module."""
__all__ = ("run",)

"""The label every line of this step carries."""
_LABEL = "rustup"

"""The lockfile section naming the pinned toolchains."""
_SECTION = "rustup"

"""The channel installed when the lockfile pins none."""
_DEFAULT_CHANNEL = "stable"


def run(parsed: Parsed) -> int:
    """Set the default toolchain to none, then install the locked channels.

    Positional contract: ``<rustup> [<jq>]``. ``jq`` stays in the list so Nix
    keeps passing the same argv; the lockfile is read here.

    WHY no default toolchain: ``rust-toolchain.toml`` stays authoritative, so a
    project that declares none must not silently build with a global stable. The
    Windows initialisation makes the same choice.
    """
    rustup = core_cli.value(parsed, "rustup")
    if not rustup:
        raise usage_error(parsed, "rustup path must not be empty")
    environment = _environment(rustup)
    # WHY a missing store binary is a hard error: this activation entry exists to
    # initialise rustup, and cargo-binstall depends on what it installs.
    if not tools.executable(rustup):
        console.error(
            f"{rustup} not found in nix store, cannot initialise the Rust toolchain",
            label=_LABEL,
        )
    _run((rustup, "default", "none"), environment)
    console.say("default toolchain set to none", label=_LABEL)
    document = locks.read(locks.discover().lockfile)
    for channel in _channels(document):
        spec = _spec(channel, document)
        if _present(rustup, spec, environment):
            console.say(f"{spec} toolchain already present", label=_LABEL)
            continue
        console.say(
            f"installing {spec} toolchain for cargo-binstall fallback", label=_LABEL
        )
        _run((rustup, "toolchain", "install", spec, "--no-self-update"), environment)
    return 0


def _channels(document: JSON | None) -> tuple[str, ...]:
    """Return the channels the ``rustup`` section names, or the bare default.

    WHY the fallback: a lockfile that pins no toolchain yet names none, so the
    bare stable channel installs then.
    """
    return tuple(locks.section(document, _SECTION)) or (_DEFAULT_CHANNEL,)


def _spec(channel: str, document: JSON | None) -> str:
    """Return the toolchain install spec for ``channel``.

    WHY only a nightly pin becomes the spec: the ``-YYYY-MM-DD`` archive suffix is
    valid for nightly alone, and stable/beta are rolling channels that reject it,
    so their lockfile pin is tracked rather than appended to the spec.
    """
    version, _, _ = locks.pin_fields(locks.pin(document, _SECTION, channel))
    return version if version.startswith("nightly") else channel


def _present(rustup: str, spec: str, environment: Mapping[str, str]) -> bool:
    """Return whether ``rustup`` already lists a toolchain starting with ``spec``."""
    listed = stream.run(
        (rustup, "toolchain", "list"),
        display=stream.Display.LIVE,
        label=_LABEL,
        env=environment,
        check=False,
        out=sys.stderr,
        err=sys.stderr,
    )
    return any(line.startswith(spec) for line in listed.stdout.splitlines())


def _environment(rustup: str) -> dict[str, str]:
    """Return the child environment with rustup's own directory on ``PATH``.

    WHY: rustup resolves the toolchain's proxies from its install directory, so a
    child that only knows the absolute binary finds no proxy for the toolchain it
    is expected to use.
    """
    directory = str(Path(rustup).parent)
    return {**os.environ, "PATH": f"{directory}{os.pathsep}{os.environ['PATH']}"}


def _run(argv: tuple[str, ...], environment: Mapping[str, str]) -> None:
    """Run one rustup command and report a non-zero exit as a failure.

    Raises:
        PackagesError: with the child's status, so activation fails the step.
    """
    completed = stream.run(
        argv,
        display=stream.Display.LIVE,
        label=_LABEL,
        env=environment,
        check=False,
    )
    if not completed.ok:
        console.error(
            f"'{' '.join(argv)}' failed",
            label=_LABEL,
            code=max(completed.returncode, 1),
        )
