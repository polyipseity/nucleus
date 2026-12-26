"""Writing and verifying the managed Vagrant provider registry."""

import json
import os
import re
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import cast

from nucleus.core import fs, jsonio, stream
from nucleus.core.jsonio import JSON
from nucleus_packages import console, locks, tools

"""Public API of this module."""
__all__ = ("run",)

"""The label every line of this step carries."""
_LABEL = "vagrant"

"""The file, inside ``VAGRANT_HOME``, that registers the installed plugins."""
_STATE_FILE = "plugins.json"

"""A plugin name as ``vagrant plugin list`` prints it."""
_NAME = re.compile(r"[A-Za-z][A-Za-z0-9_-]*")

"""The characters ``awk`` stripped from a listed version before comparing it."""
_VERSION_NOISE = str.maketrans("", "", "(),")


def run(argv: Sequence[str]) -> int:
    """Write the managed provider registry and verify every provider loads.

    Positional contract: ``<vagrant> <jq> <gawk> <tr> <VAGRANT_HOME>
    <registry-json>``, where the registry is Vagrant's own ``plugins.json``
    shape: ``{"version": "1", "installed": {"<plugin>": {...}}}``.

    WHY ``gawk`` and ``tr`` stay in the argument list though the listing is parsed
    here: activation runs with no awk or tr on PATH, so Nix passes both as store
    paths positionally.

    The gems themselves arrive from the Nix store through the wrapper's
    ``GEM_PATH``, so nothing is fetched. A provider Vagrant cannot resolve is
    reported here rather than surfacing later as an unusable provider during
    ``vagrant up``.
    """
    if len(argv) != 6:
        console.error(
            "usage: install-vagrant-plugins <vagrant> <jq> <gawk> <tr> "
            "<VAGRANT_HOME> <registry-json>",
            label=_LABEL,
        )
    vagrant, home, registry_document = argv[0], argv[4], argv[5]
    if not tools.executable(vagrant):
        console.error(f"vagrant is not executable at {vagrant}", label=_LABEL)
    registry, declared = _registry(registry_document)
    wanted = _wanted(declared)
    state_file = Path(home) / _STATE_FILE
    fs.ensure_dir(Path(home))
    _check_unmanaged(state_file, declared)
    fs.write_text(state_file, _canonical(registry))
    reported = _listing(vagrant, Path(home))
    missing = [pair for pair in wanted if pair not in reported]
    if missing:
        name, version = missing[0]
        console.error(
            f"provider {name} {version} did not load; vagrant reports: "
            f"{_reported(reported)}",
            label=_LABEL,
        )
    console.done(label=_LABEL)
    return 0


def _registry(document: str) -> tuple[dict[str, JSON], dict[str, JSON]]:
    """Return the registry document and its declared providers.

    WHY both: the whole document is what gets written to ``plugins.json``, and the
    ``installed`` object is what the verification walks.
    """
    try:
        parsed = jsonio.loads(document, source="Vagrant provider registry")
    except ValueError as error:
        console.error(f"could not parse the managed registry: {error}", label=_LABEL)
    if not isinstance(parsed, dict):
        console.error(
            "the managed Vagrant provider registry is not a JSON object", label=_LABEL
        )
    registry = cast("dict[str, JSON]", parsed)
    declared = registry.get("installed")
    if not isinstance(declared, dict) or not declared:
        console.error(
            "the managed Vagrant provider registry declares no providers",
            label=_LABEL,
        )
    return (registry, cast("dict[str, JSON]", declared))


def _wanted(installed: Mapping[str, JSON]) -> list[tuple[str, str]]:
    """Return the ``(provider, gem-version)`` pairs the registry declares."""
    wanted: list[tuple[str, str]] = []
    for name, entry in installed.items():
        declared = locks.object_of(entry) or {}
        version = declared.get("gem_version")
        wanted.append((name, version if isinstance(version, str) else ""))
    return wanted


def _check_unmanaged(state_file: Path, installed: Mapping[str, JSON]) -> None:
    """Refuse a registry file that registers a provider this repository does not own.

    WHY the key sets and not the bytes: Vagrant rewrites this file whenever a
    plugin command runs, so its formatting is not ours to assert. What must not
    happen is a provider disappearing from the registry because this repository
    never knew about it.

    WHY an unreadable file is a refusal rather than a rewrite: without a listing
    there is no way to tell a managed provider from one another tool installed,
    and overwriting it would drop the second kind silently.
    """
    if not state_file.is_file():
        return
    try:
        document = locks.object_of(jsonio.read(state_file))
    except (OSError, ValueError) as error:
        console.error(
            f"could not read {state_file} to compare providers: {error}", label=_LABEL
        )
    present = document.get("installed") if document is not None else None
    declared = locks.object_of(present) or {}
    registered = " ".join(sorted(declared))
    managed = " ".join(sorted(installed))
    if registered != managed:
        console.error(
            f"{state_file} registers providers this repo does not manage "
            f"[{registered}]; remove them with 'vagrant plugin uninstall' before "
            "applying",
            label=_LABEL,
        )


def _canonical(registry: dict[str, JSON]) -> str:
    """Return ``registry`` as sorted, compact JSON with one trailing newline."""
    return json.dumps(registry, sort_keys=True, separators=(",", ":")) + "\n"


def _listing(vagrant: str, home: Path) -> set[tuple[str, str]]:
    """Return the ``(plugin, version)`` pairs ``vagrant plugin list`` reports."""
    completed = stream.run(
        (vagrant, "plugin", "list"),
        display=stream.Display.LIVE,
        label=_LABEL,
        env={**os.environ, "VAGRANT_HOME": str(home)},
        check=False,
        out=sys.stderr,
        err=sys.stderr,
    )
    reported: set[tuple[str, str]] = set()
    for line in completed.stdout.splitlines():
        fields = line.split()
        if len(fields) < 2 or not _NAME.fullmatch(fields[0]):
            continue
        if not fields[1].startswith("("):
            continue
        reported.add((fields[0], fields[1].translate(_VERSION_NOISE)))
    return reported


def _reported(reported: set[tuple[str, str]]) -> str:
    """Return the listing as one space-separated string, or ``none`` when empty."""
    joined = " ".join(f"{name} {version}" for name, version in sorted(reported))
    return joined or "none"
