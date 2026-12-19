"""Deploy macOS ``.app`` bundles through LaunchServices.

LaunchServices does not follow symlinks when it discovers Service provider
bundles, so a ``home.file`` link into the store is invisible to it and each
bundle is copied into ``~/Applications`` instead.

The service is also enabled in ``NSServicesStatus`` so it appears in the Services
menu and the right-click context menu without a manual toggle in System Settings
> Extensions > Services. ``presentation_modes`` (macOS 14+) replaces the legacy
``enabled_context_menu``/``enabled_services_menu`` booleans.
"""

import json
import shutil
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from nucleus_macos import _support
from nucleus_macos.services_menu import LSREGISTER

"""Public API of this module."""
__all__ = ("APP_DIR", "NAME", "run")

"""The activation step name."""
NAME = "macos-deploy-app-bundles"

"""The label every line from this step carries."""
_LABEL = "app-bundles"

"""Where the bundles are deployed, relative to the home directory."""
APP_DIR = Path("Applications")

"""The domain the enablement dictionary lives in."""
_PBS_DOMAIN = "pbs"


def run(argv: Sequence[str]) -> int:
    """Deploy every declared bundle and enable its service.

    ``argv`` carries one JSON array of bundle records.
    """
    if len(argv) != 1:
        _support.fail(
            _LABEL,
            "usage: nucleus apply internal macos deploy_app_bundles '<bundles-json>'",
        )
    entries = _entries(argv[0])
    home = _support.home()
    app_root = home / APP_DIR
    emitted = _support.create_directory(app_root, _LABEL, False)
    for entry in entries:
        app_path = app_root / entry.app_dir
        # WHY the writable walk: a deployed copy inherits the store's read-only
        # mode bits, and removal needs write permission on each directory.
        emitted = _support.make_writable(app_path, _LABEL, emitted)
        _support.remove_tree(app_path, _LABEL)
        shutil.copytree(entry.source, app_path, symlinks=True)
        _register(app_path)
        _support.run(
            (
                _support.DEFAULTS,
                "write",
                _PBS_DOMAIN,
                "NSServicesStatus",
                "-dict-add",
                entry.enablement_key,
                f"<dict><key>presentation_modes</key>{entry.presentation_modes}</dict>",
            )
        )
    return 0


@dataclass(frozen=True)
class Entry:
    """One deployed bundle, with the fields the deploy and its key need."""

    app_dir: str
    source: Path
    bundle_id: str
    menu_item: str
    message: str
    presentation_modes: str

    @property
    def enablement_key(self) -> str:
        """Return the ``NSServicesStatus`` key, in the format macOS parses."""
        return f"{self.bundle_id} - {self.menu_item} - {self.message}"


def _entries(document: str) -> list[Entry]:
    """Decode the bundle array, failing on anything but objects of strings."""
    try:
        decoded = json.loads(document)
    except json.JSONDecodeError as cause:
        _support.fail(_LABEL, f"invalid bundle JSON: {cause}")
    if not isinstance(decoded, list):
        _support.fail(_LABEL, "expected a JSON array of bundles")
    entries: list[Entry] = []
    for item in decoded:
        if not isinstance(item, dict):
            _support.fail(_LABEL, "each bundle must be an object")
        record: dict[str, str] = {}
        for key in (
            "appDir",
            "source",
            "bundleId",
            "menuItem",
            "message",
            "presentationModesDict",
        ):
            value = item.get(key)
            if not isinstance(value, str):
                _support.fail(_LABEL, f"each bundle needs a string {key!r}")
            record[key] = value
        entries.append(
            Entry(
                Path(record["appDir"]).name,
                Path(record["source"]),
                record["bundleId"],
                record["menuItem"],
                record["message"],
                record["presentationModesDict"],
            )
        )
    return entries


def _register(app_path: Path) -> None:
    """Register the bundle with LaunchServices, tolerating a rejected bundle."""
    # WHY the failure is ignored: LaunchServices rejects unsigned bundles, which is
    # not a deployment failure, and the bundle still launches.
    _support.run((LSREGISTER, "-R", "-f", str(app_path)))
