"""The ``lockfile`` subcommand: query each tool and rewrite the pins atomically.

The shell kept every pin in one jq document in memory, ran the section queries in
a fixed order, and wrote the file once at the end through a sibling temporary
file. That shape survives here: no updater touches disk, ``--verify`` compares
the in-memory document against the file and never writes, and a write failure
reports one error instead of a partial file.
"""

import sys
import tempfile
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from nucleus.core import jsonio, process
from nucleus_update import console, context, document, sections, updaters, usage, verify

"""Public API of this module."""
__all__ = ("Options", "run")

"""The lockfile the subcommand rewrites, relative to the checkout."""
_LOCKFILE = Path("src") / "lockfiles" / "lockfile.json"


@dataclass(frozen=True, slots=True)
class Options:
    """The ``lockfile`` flags after the shell parsed them."""

    selection: str = ""
    verify: bool = False
    verify_installed: bool = False


def run(root: Path, arguments: Sequence[str]) -> int:
    """Run ``update lockfile`` and return its exit code."""
    lockfile = root / _LOCKFILE
    context.require_command("jq")
    if not lockfile.is_file():
        console.error(f"lockfile not found at {lockfile}")
    options = _parse(arguments)
    if options is None:
        return 0
    selection = _selection(options.selection)
    if options.verify_installed:
        return verify.run(root, context.host_name())
    body = _load(lockfile)
    state = updaters.State(document=body)
    for name in _PIPELINE:
        wanted = (
            sections.suggestions_enabled(selection, name)
            if name.startswith("suggestions")
            else sections.section_enabled(selection, name)
        )
        if wanted:
            _apply(name, root, state)
    if options.verify:
        return _verify(lockfile, body)
    if not state.changed:
        console.say("no changes — lockfile up to date")
        return 0
    body["updated"] = context.updated_stamp()
    try:
        jsonio.write_atomic(lockfile, body)
    except OSError as error:
        console.error_line(f"cannot write {_LOCKFILE}: {error}")
        return 1
    console.say(f"wrote {_LOCKFILE}")
    return 0


def _parse(arguments: Sequence[str]) -> Options | None:
    """Parse the flags, print a listing, or raise ``UpdateError`` for a bad one."""
    selection = ""
    verify_mode = False
    verify_installed = False
    index = 0
    while index < len(arguments):
        token = arguments[index]
        match token:
            case "--help":
                usage.write_lockfile()
                return None
            case "--list-sections":
                for name in sections.VALID_SECTIONS:
                    sys.stdout.write(f"{name}\n")
                return None
            case "--sections":
                if index + 1 >= len(arguments):
                    raise console.UpdateError("--sections needs a value")
                index += 1
                selection = arguments[index]
            case "--verify":
                verify_mode = True
            case "--verify-installed":
                verify_installed = True
            case _:
                raise console.UpdateError(f"unknown flag: {token}")
        index += 1
    return Options(
        selection=selection,
        verify=verify_mode,
        verify_installed=verify_installed,
    )


def _selection(selection: str) -> tuple[str, ...]:
    """Normalize ``--sections`` and warn for every section with no updater."""
    try:
        tokens = sections.normalize(selection)
    except sections.UnknownSectionError as error:
        raise console.UpdateError(str(error)) from error
    for token in tokens:
        if token in sections.MANUAL_SECTIONS:
            console.warn(f"section '{token}' has no updater — kept manual")
    return tokens


def _load(lockfile: Path) -> document.Object:
    """Read the lockfile as the one mutable document every updater shares."""
    try:
        parsed = jsonio.read(lockfile)
    except (OSError, ValueError) as error:
        raise console.UpdateError(f"{lockfile}: {error}") from error
    body = document.as_object(parsed)
    if body is None:
        raise console.UpdateError(f"{lockfile}: not a JSON object")
    return body


def _verify(lockfile: Path, body: document.Object) -> int:
    """Compare the in-memory document with the file and print any difference."""
    differences = _differences(lockfile, body)
    if differences:
        console.say("lockfile out of date — changes would be made:")
        sys.stdout.write(differences)
        return 1
    console.say("lockfile is up to date.")
    return 0


def _differences(lockfile: Path, body: document.Object) -> str:
    """Return ``diff``'s output between the sorted document and the lockfile."""
    handle = tempfile.NamedTemporaryFile(
        mode="w",
        encoding="utf-8",
        prefix=".lockfile.",
        suffix=".verify",
        delete=False,
    )
    temp = Path(handle.name)
    try:
        with handle:
            handle.write(jsonio.dumps(body))
        completed = process.run(("diff", str(temp), str(lockfile)), check=False)
        return completed.stdout
    finally:
        temp.unlink(missing_ok=True)


"""The sections in the order the shell ran them."""
_PIPELINE: tuple[str, ...] = (
    "winget",
    "scoop",
    "cargo-binstall",
    "bun",
    "pi",
    "uv",
    "rustup",
    "psgallery",
    "suggestions.cursor",
    "suggestions.vscode",
    "suggestions.ollama",
    "vm-setup.nixos-iso",
    "vm-setup.tart-images",
)


def _apply(name: str, root: Path, state: updaters.State) -> None:
    """Run the query one selected section owns."""
    match name:
        case "winget":
            updaters.winget(root, state)
        case "scoop":
            updaters.scoop(state)
        case "cargo-binstall":
            updaters.cargo_binstall(root, state)
        case "bun":
            updaters.bun(root, state)
        case "pi":
            updaters.pi(root, state)
        case "uv":
            updaters.uv_tools(state)
        case "rustup":
            updaters.rustup(state)
        case "psgallery":
            updaters.psgallery(state)
        case "suggestions.cursor":
            updaters.cursor_extensions(state)
        case "suggestions.vscode":
            updaters.vscode_extensions(state)
        case "suggestions.ollama":
            updaters.ollama_models(root, state)
        case "vm-setup.nixos-iso":
            updaters.nixos_iso(state)
        case "vm-setup.tart-images":
            updaters.tart_images(state)
        case _:
            raise console.UpdateError(f"lockfile section '{name}' has no updater")
