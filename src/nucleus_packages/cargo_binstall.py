"""Converging the managed cargo-binstall crate set."""

import os
import re
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path

from nucleus.core import cli as core_cli
from nucleus.core import stream
from nucleus.core.cli import Parsed
from nucleus.core.jsonio import JSON
from nucleus_packages import console, locks
from nucleus_packages.spec import optional_value, usage_error

"""Public API of this module."""
__all__ = ("run",)

"""The label every line of this step carries."""
_LABEL = "cargo-binstall"

"""The lockfile section holding the crate pins."""
_SECTION = "cargo-binstall"

"""A ``cargo install --list`` header line, ``<crate> v<version>:``."""
_HEADER = re.compile(r"^(?P<name>[A-Za-z0-9_-]+) v(?P<version>\S*)")


def run(parsed: Parsed) -> int:
    """Install the desired crates and remove the rest.

    Positional contract: ``<jq> <awk> <desired-json> <cargo> <cargo-binstall>
    [<sccache>]``. The fifth argument is required and the sixth is optional,
    because a caller with no sccache store path omits it.

    ``jq`` and ``awk`` stay in the list so Nix keeps passing the same argv; the
    crate list is read here.
    """
    cargo = core_cli.value(parsed, "cargo")
    cargo_binstall = core_cli.value(parsed, "cargo-binstall")
    sccache = optional_value(parsed, "sccache")
    if not cargo_binstall:
        raise usage_error(
            parsed, "cargo-binstall store-path bin argument (arg 5) is required"
        )
    environment = _environment(cargo, sccache)
    document = locks.read(locks.discover().lockfile)
    wanted = _desired(core_cli.value(parsed, "desired-json"))
    recorded = _recorded(environment)
    to_remove = [crate for crate in recorded if crate not in wanted]
    to_install = [
        crate for crate in wanted if _needs_install(crate, recorded, document)
    ]
    _remove(environment, to_remove)
    _install(environment, cargo_binstall, to_install, document)
    if not to_remove and not to_install:
        console.say("all managed packages already converged — skipping", label=_LABEL)
    return 0


def _environment(cargo: str, sccache: str) -> dict[str, str]:
    """Return the child environment the cargo children run with.

    WHY ``PATH`` gains cargo's directory: the crates are listed and uninstalled
    through the bare ``cargo`` command, which activation does not otherwise
    provide.

    WHY ``RUSTC_WRAPPER`` is an absolute store path: cargo-binstall's compilation
    fallback runs cargo, and Home Manager activation resets ``PATH``, so a bare
    ``sccache`` would not resolve. An empty argument leaves the wrapper unset.
    """
    environment = {
        **os.environ,
        "PATH": f"{os.environ['PATH']}{os.pathsep}{Path(cargo).parent}",
    }
    if sccache:
        environment["RUSTC_WRAPPER"] = sccache
    return environment


def _desired(document: str) -> list[str]:
    """Return the crates the desired list names.

    The optional ``binary`` field is consumed on Windows only; POSIX converges on
    the crate name.
    """
    try:
        entries = locks.desired_entries(document)
    except (TypeError, ValueError) as error:
        console.error(
            f"could not parse the desired cargo-binstall crate list: {error}",
            label=_LABEL,
        )
    crates: list[str] = []
    for entry in entries:
        name = locks.text(entry, "name")
        if not name:
            console.error(
                "the desired cargo-binstall list names a crate without a name",
                label=_LABEL,
            )
        crates.append(name)
    return crates


def _recorded(environment: Mapping[str, str]) -> dict[str, str]:
    """Return the installed crates ``cargo install --list`` reports.

    WHY a failed listing reads as empty: ``cargo`` answers non-zero before
    ``~/.cargo`` is initialised, and an empty set simply installs the desired
    crates.

    WHY the version loses its ``v`` and its trailing colon: ``cargo`` prints
    ``name v0.8.3:`` while a pin reads ``0.8.3``, and the Windows setup strips the
    same pair, so a crate at its pin is left alone rather than reinstalled on
    every activation.
    """
    completed = stream.run(
        ("cargo", "install", "--list"),
        display=stream.Display.LIVE,
        label=_LABEL,
        env=environment,
        check=False,
        out=sys.stderr,
        err=sys.stderr,
    )
    recorded: dict[str, str] = {}
    for line in completed.stdout.splitlines():
        header = _HEADER.match(line)
        if header is None:
            continue
        recorded[header.group("name")] = header.group("version").removesuffix(":")
    return recorded


def _needs_install(
    crate: str, recorded: Mapping[str, str], document: JSON | None
) -> bool:
    """Return whether ``crate`` is missing or drifted from its lockfile pin."""
    if crate not in recorded:
        return True
    version, _, rev = locks.pin_fields(locks.pin(document, _SECTION, crate))
    pin = version or rev
    return bool(pin) and recorded[crate] != pin


def _remove(environment: Mapping[str, str], crates: Sequence[str]) -> None:
    """Uninstall every crate the desired list no longer names."""
    for crate in crates:
        console.say(f"removing {crate}", label=_LABEL)
        completed = stream.run(
            ("cargo", "uninstall", crate),
            display=stream.Display.LIVE,
            label=_LABEL,
            env=environment,
            check=False,
        )
        if not completed.ok:
            console.error(
                f"'cargo uninstall {crate}' failed",
                label=_LABEL,
                code=max(completed.returncode, 1),
            )
        console.say(f"'{crate}' removed", label=_LABEL)


def _install(
    environment: Mapping[str, str],
    cargo_binstall: str,
    crates: Sequence[str],
    document: JSON | None,
) -> None:
    """Install every crate the desired list names but the host lacks."""
    for crate in crates:
        arguments = _spec(crate, document)
        console.say(f"installing {' '.join(arguments)}", label=_LABEL)
        completed = stream.run(
            (cargo_binstall, "--no-confirm", *arguments),
            display=stream.Display.LIVE,
            label=_LABEL,
            env=environment,
            check=False,
        )
        if not completed.ok:
            console.error(
                f"'{cargo_binstall} {' '.join(arguments)}' failed",
                label=_LABEL,
                code=max(completed.returncode, 1),
            )
        console.say(f"'{crate}' installed", label=_LABEL)


def _spec(crate: str, document: JSON | None) -> list[str]:
    """Return the cargo-binstall arguments for ``crate``, pinned when locked.

    WHY the split into separate arguments: a version pin is one ``crate@version``
    token, while a repository pin is a ``--git``/``--rev``/crate triple that
    cargo-binstall reads as flags.
    """
    version, source, rev = locks.pin_fields(locks.pin(document, _SECTION, crate))
    if version:
        return [f"{crate}@{version}"]
    if source and rev:
        return ["--git", source, "--rev", rev, crate]
    return [crate]
