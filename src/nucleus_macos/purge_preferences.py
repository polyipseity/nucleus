"""Purge managed macOS preference domains after a Nix store integrity check."""

import os
from collections.abc import Sequence
from pathlib import Path

from nucleus_macos import _support

"""Public API of this module."""
__all__ = ("NAME", "run")

"""The activation step name."""
NAME = "macos-purge-preferences"


def run(argv: Sequence[str]) -> int:
    """Verify the store, then clear each managed domain and its plists."""
    if argv:
        _support.fail(NAME, "usage: macos-purge-preferences")
    store_bin = os.environ.get("NIX_STORE_BIN")
    domains = os.environ.get("MANAGED_PREF_DOMAINS")
    if not bool(store_bin):
        _support.fail(NAME, "NIX_STORE_BIN is not set")
    if domains is None:
        _support.fail(NAME, "MANAGED_PREF_DOMAINS is not set")
    completed = _support.capture(
        (store_bin, "--verify", "--check-contents"), label=NAME
    )
    if completed.returncode != 0:
        _support.warn(
            NAME,
            "store integrity check failed, skipping managed preference purge for safety",
        )
        return 0
    preferences = _support.home() / "Library/Preferences"
    by_host = preferences / "ByHost"
    for domain in domains.split():
        variants = [domain]
        if domain == "NSGlobalDomain":
            variants.append(".GlobalPreferences")
        for variant in variants:
            _support.run((_support.DEFAULTS, "delete", variant))
            _remove(preferences, f"{variant}.plist")
            _remove_prefix(by_host, f"{variant}.")
    return 0


def _remove(directory: Path, name: str) -> None:
    """Delete ``directory/name`` when it is a regular file."""
    if not directory.is_dir():
        return
    candidate = directory / name
    if candidate.is_file():
        candidate.unlink()


def _remove_prefix(directory: Path, prefix: str) -> None:
    """Delete regular files in ``directory`` whose name starts with ``prefix``."""
    if not directory.is_dir():
        return
    for candidate in directory.iterdir():
        if candidate.is_file() and candidate.name.startswith(prefix):
            candidate.unlink()
