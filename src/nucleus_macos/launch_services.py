"""Register default application handlers with ``duti``."""

import json
from collections.abc import Sequence

from nucleus_macos import _support

"""Public API of this module."""
__all__ = ("NAME", "run")

"""The activation step name."""
NAME = "macos-configure-launch-services"


def run(argv: Sequence[str]) -> int:
    """Register every UTI in the handler spec passed as argv[1]."""
    if len(argv) != 2:
        _support.fail(
            NAME,
            "usage: macos-configure-launch-services <duti> <handler-spec-json>",
        )
    duti, document = argv
    for bundle_id, utis in _handlers(document):
        register_handler(duti, bundle_id, utis)
    return 0


def register_handler(duti: str, bundle_id: str, utis: Sequence[str]) -> None:
    """Point each UTI at ``bundle_id`` or stop the step."""
    for uti in utis:
        completed = _support.run((duti, "-s", bundle_id, uti, "all"))
        if completed.returncode != 0:
            _support.fail(
                NAME,
                f"failed to register LaunchServices handler {bundle_id} for UTI {uti}.",
            )


def _handlers(document: str) -> list[tuple[str, list[str]]]:
    """Decode the ``{bundle_id, utis}`` array into pairs."""
    try:
        decoded = json.loads(document)
    except json.JSONDecodeError as cause:
        _support.fail(NAME, f"invalid JSON: {cause}")
    if not isinstance(decoded, list):
        _support.fail(NAME, "expected a JSON array of handler objects")
    handlers: list[tuple[str, list[str]]] = []
    for entry in decoded:
        if not isinstance(entry, dict):
            _support.fail(NAME, "expected a JSON array of handler objects")
        bundle_id = entry.get("bundle_id")
        utis = entry.get("utis")
        if not isinstance(bundle_id, str) or not isinstance(utis, list):
            _support.fail(NAME, "each handler needs a bundle_id and a utis array")
        names: list[str] = []
        for uti in utis:
            if not isinstance(uti, str):
                _support.fail(NAME, "each utis entry must be a string")
            names.append(uti)
        handlers.append((bundle_id, names))
    return handlers
