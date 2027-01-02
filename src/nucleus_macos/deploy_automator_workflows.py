"""Deploy macOS Automator workflow bundles and their Services-menu entries.

WHY one ``defaults write`` for the whole dictionary: ``defaults write -dict-add``
cannot parse keys with spaces or parentheses, because its parser splits on spaces
regardless of shell quoting. The dictionary is therefore accumulated and written
in one shot.

WHY the stale prune: macOS re-registers an ``NSServicesStatus`` entry for every
bundle left in ``~/Library/Services``, so a leftover keeps its old Finder label
even after the dictionary rewrite drops its enablement key. Only bundles whose
readable CFBundleIdentifier is ``com.nucleus.*`` are removed, and the declared set
is this activation's workflow list, so anything else is a leftover from an
earlier preset set.
"""

import json
import shutil
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from nucleus_macos import _support

"""Public API of this module."""
__all__ = ("NAME", "SERVICES_DIR", "run")

"""The activation step name."""
NAME = "macos-deploy-automator-workflows"

"""The label every line from this step carries."""
_LABEL = "automator-workflows"

"""Where the workflows are deployed, relative to the home directory."""
SERVICES_DIR = Path("Library/Services")

"""The bundle identifier prefix that proves a workflow is ours."""
_OWNED_PREFIX = "com.nucleus."

"""The icon every workflow bundle carries, relative to the bundle."""
THUMBNAIL = Path("Contents/QuickLook/Thumbnail.png")

"""The domain the enablement dictionary lives in."""
_PBS_DOMAIN = "pbs"


@dataclass(frozen=True)
class Workflow:
    """One deployed workflow, with the fields the deploy and its key need."""

    directory: str
    source: Path
    enablement_key: str
    presentation_modes: str


def run(argv: Sequence[str]) -> int:
    """Prune, deploy, register icons, then write the enablement dictionary.

    ``argv`` carries the workflow JSON, the icon tool, the defaults tool, and the
    metadata importer, in that order.
    """
    if len(argv) != 4:
        _support.fail(
            _LABEL,
            "usage: nucleus apply internal macos deploy_automator_workflows "
            "'<workflows-json>' <set-icon> <defaults> <mdimport>",
        )
    document, set_icon, defaults, mdimport = argv
    workflows = _workflows(document)
    services = _support.home() / SERVICES_DIR
    emitted = _support.create_directory(services, _LABEL, False)
    _prune(services, workflows, defaults)
    entries: list[str] = []
    for workflow in workflows:
        target = services / workflow.directory
        _support.remove_tree(target, _LABEL)
        shutil.copytree(workflow.source, target, symlinks=True)
        emitted = _support.make_writable(target, _LABEL, emitted)
        # Register Thumbnail.png with IconServices so Finder shows the SF Symbol.
        _support.run((set_icon, str(target / THUMBNAIL), str(target)))
        _support.run((mdimport, str(target)))
    for workflow in workflows:
        # Key text is XML-escaped: spaces and parens are safe, but < > & are not.
        entries.append(
            f"<key>{workflow.enablement_key}</key>"
            f"<dict><key>presentation_modes</key>{workflow.presentation_modes}</dict>"
        )
    _support.run(
        (
            defaults,
            "write",
            _PBS_DOMAIN,
            "NSServicesStatus",
            f"<dict>{''.join(entries)}</dict>",
        )
    )
    return 0


def _workflows(document: str) -> list[Workflow]:
    """Decode the workflow array, failing on anything but objects of strings."""
    try:
        decoded = json.loads(document)
    except json.JSONDecodeError as cause:
        _support.fail(_LABEL, f"invalid workflow JSON: {cause}")
    if not isinstance(decoded, list):
        _support.fail(_LABEL, "expected a JSON array of workflows")
    workflows: list[Workflow] = []
    for item in decoded:
        if not isinstance(item, dict):
            _support.fail(_LABEL, "each workflow must be an object")
        fields: dict[str, str] = {}
        for key in ("dir", "source", "enablementKey", "presentationModesDict"):
            value = item.get(key)
            if not isinstance(value, str):
                _support.fail(_LABEL, f"each workflow needs a string {key!r}")
            fields[key] = value
        workflows.append(
            Workflow(
                fields["dir"],
                Path(fields["source"]),
                fields["enablementKey"],
                fields["presentationModesDict"],
            )
        )
    return workflows


def _prune(services: Path, workflows: Sequence[Workflow], defaults: str) -> None:
    """Remove every deployed workflow this activation does not declare."""
    desired = {workflow.directory for workflow in workflows}
    for installed in sorted(services.glob("*.workflow")):
        if installed.name in desired:
            continue
        # WHY a missing identifier keeps the bundle: a bundle whose
        # CFBundleIdentifier cannot be read is not provably ours.
        read = _support.capture(
            (defaults, "read", str(installed / "Contents/Info"), "CFBundleIdentifier"),
            label=_LABEL,
        )
        if read.returncode != 0:
            continue
        if read.stdout.strip().startswith(_OWNED_PREFIX):
            _support.remove_tree(installed, _LABEL)
