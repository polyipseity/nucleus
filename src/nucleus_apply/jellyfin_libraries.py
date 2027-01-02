"""Converge Jellyfin library folders declared in the user registry.

A library names paths and a collection type. The declared options shape the
scanner, and the comparison canonicalises both sides first, because Jellyfin
returns many fields the declaration never sets. Runs after the account sync, so
provisioning has an admin to authenticate as.
"""

import sys
import urllib.parse
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import cast

from nucleus.core import output
from nucleus.core.jsonio import JSON
from nucleus.core.output import Level
from nucleus_apply import jellyfin_accounts, stages

"""Public API of this module."""
__all__ = ("Library", "provision_libraries")

"""The Jellyfin identity display name every line reports under."""
_COMMAND = stages.JELLYFIN.name

"""The image kinds the options payload carries, in declaration order."""
_IMAGE_KINDS = ("Backdrop", "Logo", "Primary")

"""The collection type Jellyfin files every declared library under."""
_COLLECTION_TYPE = "MusicVideo"


@dataclass(frozen=True, slots=True)
class Library:
    """One declared library folder."""

    owner: str
    """The registry user that declared it."""

    name: str
    """The library name; the merge key, compared case-insensitively."""

    collection_type: str
    """The Jellyfin collection type."""

    paths: tuple[str, ...]
    """The folder paths, with ``~`` already resolved."""

    options: Mapping[str, JSON]
    """The declared scan options."""


def provision_libraries(
    server: jellyfin_accounts.Server,
    libraries: Sequence[Library],
    credentials: Sequence[jellyfin_accounts.Credentials],
    *,
    wait: Callable[[float], None],
    reset: jellyfin_accounts.PasswordReset | None = None,
) -> tuple[Library, ...]:
    """Create or update every declared library, returning the ones converged.

    A duplicate name is reported and the first declaration wins, so two users
    declaring the same library cannot race each other.
    """
    if not libraries:
        return ()
    if not jellyfin_accounts.ready(server, wait):
        jellyfin_accounts.report(
            _COMMAND,
            Level.WARNING,
            f"API at {server.base_url} is not reachable, skipping library convergence.",
        )
        return ()
    token = jellyfin_accounts.admin_token(server, credentials, wait, reset=reset)
    listed = jellyfin_accounts.call(
        server, "GET", "/Library/VirtualFolders", token=token
    )
    if listed.status != 200:
        jellyfin_accounts.report(
            _COMMAND,
            Level.WARNING,
            "failed to list virtual folders, skipping convergence.",
        )
        return ()
    existing = _by_name(listed.body)
    converged: list[Library] = []
    for library in _merged(libraries):
        if _converge(server, library, existing, token):
            converged.append(library)
    return tuple(converged)


def _merged(libraries: Sequence[Library]) -> tuple[Library, ...]:
    """Return the declarations with duplicate names collapsed to the first."""
    merged: dict[str, Library] = {}
    for library in libraries:
        key = library.name.lower()
        if key in merged:
            jellyfin_accounts.report(
                _COMMAND,
                Level.WARNING,
                f"duplicate library name '{library.name}' from user "
                f"'{library.owner}', keeping first declaration from "
                f"'{merged[key].owner}'.",
            )
            continue
        merged[key] = library
    return tuple(merged.values())


def _by_name(body: JSON) -> Mapping[str, Mapping[str, JSON]]:
    """Return the listed virtual folders keyed by lower-cased name."""
    if not isinstance(body, list):
        return dict[str, Mapping[str, JSON]]()
    listed: dict[str, Mapping[str, JSON]] = {}
    for folder in cast("Sequence[JSON]", body):
        if not isinstance(folder, dict):
            continue
        name = jellyfin_accounts.as_object(folder).get("Name")
        if isinstance(name, str) and name:
            listed[name.lower()] = jellyfin_accounts.as_object(folder)
    return listed


def _converge(
    server: jellyfin_accounts.Server,
    library: Library,
    existing: Mapping[str, Mapping[str, JSON]],
    token: str,
) -> bool:
    """Create the library, or update its options, returning whether it converged."""
    options = _options(library.options)
    current = existing.get(library.name.lower())
    if current is None:
        query = urllib.parse.urlencode(
            [
                ("name", library.name),
                ("collectionType", library.collection_type),
                *(("paths", path) for path in library.paths),
            ]
        )
        created = jellyfin_accounts.call(
            server,
            "POST",
            f"/Library/VirtualFolders?{query}",
            token=token,
            body={
                "LibraryOptions": options,
                "Paths": list(library.paths),
                "RefreshLibrary": True,
            },
        )
        if created.status != 204:
            jellyfin_accounts.report(
                _COMMAND,
                Level.WARNING,
                f"failed to create library '{library.name}', HTTP {created.status}.",
            )
            return False
        jellyfin_accounts.report(
            _COMMAND,
            None,
            f"created library '{library.name}', {library.collection_type}.",
        )
        _refresh(server, token)
        return True
    if _matches(current.get("LibraryOptions"), options):
        return True
    identifier = current.get("ItemId") or current.get("Id")
    if not isinstance(identifier, str) or not identifier:
        jellyfin_accounts.report(
            _COMMAND,
            Level.WARNING,
            f"library '{library.name}' has no id, skipping its option update.",
        )
        return False
    updated = jellyfin_accounts.call(
        server,
        "POST",
        "/Library/VirtualFolders/LibraryOptions",
        token=token,
        body={"Id": identifier, "LibraryOptions": options},
    )
    if updated.status != 204:
        jellyfin_accounts.report(
            _COMMAND,
            Level.WARNING,
            f"failed to update library options for '{library.name}', "
            f"HTTP {updated.status}.",
        )
        return False
    jellyfin_accounts.report(
        _COMMAND, None, f"updated library options for '{library.name}'."
    )
    _refresh(server, token)
    return True


def _refresh(server: jellyfin_accounts.Server, token: str) -> None:
    """Ask the server to rescan, best effort.

    WHY the reply is discarded: a scan is asynchronous and has no result to read,
    so a failure here shows up as a stale library and not as a wrong answer.
    """
    jellyfin_accounts.call(server, "POST", "/Library/Refresh", token=token)


def _options(declared: Mapping[str, JSON]) -> dict[str, JSON]:
    """Return the LibraryOptions payload the declaration describes."""
    images = _images(declared)
    fetchers = _strings(declared.get("imageFetchers"))
    return {
        "Enabled": _on(declared.get("enabled")),
        "EnableRealtimeMonitor": _on(declared.get("enableRealtimeMonitor")),
        "EnableEmbeddedTitles": _on(declared.get("enableEmbeddedTitles")),
        "EnableEmbeddedExtrasTitles": bool(declared.get("enableEmbeddedExtrasTitles")),
        "AllowEmbeddedSubtitles": _text(declared.get("allowEmbeddedSubtitles")),
        # WHY empty: the declaration sets no remote metadata saver, and Jellyfin
        # would otherwise write whatever a previous run left behind.
        "MetadataSavers": [],
        "SaveLocalMetadata": declared.get("saveLocalMetadata") is True,
        "EnableChapterImageExtraction": _on(
            declared.get("enableChapterImageExtraction")
        ),
        "ExtractChapterImagesDuringLibraryScan": bool(
            declared.get("extractChapterImagesDuringLibraryScan")
        ),
        "EnableTrickplayImageExtraction": _on(
            declared.get("enableTrickplayImageExtraction")
        ),
        "ExtractTrickplayImagesDuringLibraryScan": bool(
            declared.get("extractTrickplayImagesDuringLibraryScan")
        ),
        "SaveTrickplayWithMedia": declared.get("saveTrickplayWithMedia") is True,
        "TypeOptions": [
            {
                "Type": _COLLECTION_TYPE,
                "ImageFetchers": fetchers,
                "ImageFetcherOrder": fetchers,
                "MetadataFetchers": [],
                "ImageOptions": images,
            }
        ],
    }


def _images(declared: Mapping[str, JSON]) -> list[JSON]:
    """Return the declared image options in the order Jellyfin expects."""
    selected = declared.get("imageOptions")
    if not isinstance(selected, dict):
        return []
    declared_images = jellyfin_accounts.as_object(selected)
    images: list[JSON] = []
    for kind in _IMAGE_KINDS:
        entry = declared_images.get(kind)
        if not isinstance(entry, dict):
            continue
        values = jellyfin_accounts.as_object(entry)
        image: dict[str, JSON] = {
            "Type": kind,
            "Limit": _integer(values.get("limit")),
        }
        # WHY only when declared: Jellyfin distinguishes an absent minimum width
        # from zero, and sending zero would accept every thumbnail.
        if values.get("minWidth") is not None:
            image["MinWidth"] = _integer(values.get("minWidth"))
        images.append(image)
    return images


def _canonical(options: JSON) -> JSON:
    """Return the options in the one shape both sides are compared in.

    Jellyfin returns fields the declaration never sets, so the comparison reads
    only what a declaration can express.
    """
    if not isinstance(options, dict):
        return None
    values = jellyfin_accounts.as_object(options)
    type_options = values.get("TypeOptions")
    first: Mapping[str, JSON] = dict[str, JSON]()
    if isinstance(type_options, list):
        for candidate in cast("Sequence[JSON]", type_options):
            if isinstance(candidate, dict) and jellyfin_accounts.as_object(candidate):
                first = jellyfin_accounts.as_object(candidate)
                break
    images: list[JSON] = []
    declared_images = first.get("ImageOptions")
    if isinstance(declared_images, list):
        for candidate in cast("Sequence[JSON]", declared_images):
            if not isinstance(candidate, dict):
                continue
            values_of_image = jellyfin_accounts.as_object(candidate)
            entry: dict[str, JSON] = {
                "Type": _text(values_of_image.get("Type")),
                "Limit": _integer(values_of_image.get("Limit")),
            }
            if values_of_image.get("MinWidth") is not None:
                entry["MinWidth"] = _integer(values_of_image.get("MinWidth"))
            images.append(entry)
    canonical: dict[str, JSON] = {
        "Enabled": _on(values.get("Enabled")),
        "EnableRealtimeMonitor": _on(values.get("EnableRealtimeMonitor")),
        "EnableEmbeddedTitles": _on(values.get("EnableEmbeddedTitles")),
        "EnableEmbeddedExtrasTitles": values.get("EnableEmbeddedExtrasTitles") is True,
        "AllowEmbeddedSubtitles": _text(values.get("AllowEmbeddedSubtitles")),
        "MetadataSavers": list[JSON](),
        "SaveLocalMetadata": values.get("SaveLocalMetadata") is True,
        "EnableChapterImageExtraction": _on(values.get("EnableChapterImageExtraction")),
        "ExtractChapterImagesDuringLibraryScan": bool(
            values.get("ExtractChapterImagesDuringLibraryScan")
        ),
        "EnableTrickplayImageExtraction": _on(
            values.get("EnableTrickplayImageExtraction")
        ),
        "ExtractTrickplayImagesDuringLibraryScan": bool(
            values.get("ExtractTrickplayImagesDuringLibraryScan")
        ),
        "SaveTrickplayWithMedia": values.get("SaveTrickplayWithMedia") is True,
        "TypeOptions": [
            {
                "Type": _text(first.get("Type")),
                "ImageFetchers": _strings(first.get("ImageFetchers")),
                "ImageFetcherOrder": _strings(first.get("ImageFetcherOrder")),
                "MetadataFetchers": list[JSON](),
                "ImageOptions": images,
            }
        ]
        if first
        else list[JSON](),
    }
    return canonical


def _matches(current: JSON, desired: Mapping[str, JSON]) -> bool:
    """Return whether the server already holds the declared options."""
    return _canonical(current) == _canonical(desired)


def _text(value: JSON) -> str:
    """Return ``value`` when it is text, and an empty string otherwise."""
    return value if isinstance(value, str) else ""


def _integer(value: JSON) -> int:
    """Return ``value`` as an integer, and zero otherwise."""
    return value if isinstance(value, int) and not isinstance(value, bool) else 0


def _on(value: JSON) -> bool:
    """Return whether an option Jellyfin defaults to true is on.

    WHY the explicit false test: ``value or default`` also skips an explicit
    ``false``, pushing ``true`` back to the server and silently re-enabling an
    option the user turned off. Only a value the declaration really sets to
    false, or the server really reports as false, is off.
    """
    return value is not False


def _strings(value: JSON) -> list[str]:
    """Return the text entries of ``value``, dropping everything else."""
    if not isinstance(value, list):
        return []
    return [item for item in cast("Sequence[JSON]", value) if isinstance(item, str)]


def libraries(
    records: Iterable[Mapping[str, JSON]],
    repo_root: Path,
    *,
    decrypt: Callable[[Path], Mapping[str, JSON]],
) -> tuple[tuple[Library, ...], tuple[jellyfin_accounts.Credentials, ...]]:
    """Return the declared libraries and the credentials that reach them.

    The credential list comes from the same declarations, because the library
    pass authenticates as one of the declared accounts.
    """
    declared: list[Library] = []
    credentials: list[jellyfin_accounts.Credentials] = []
    for record in records:
        name = record.get("name")
        if not isinstance(name, str):
            continue
        libraries_of_user, credentials_of_user = _declared(record)
        if not libraries_of_user:
            continue
        home = record.get("homeDirectory")
        home_dir = Path(home) if isinstance(home, str) else Path.home()
        secret_file = repo_root / "src" / "secrets" / "users" / f"{name}.yml"
        if not secret_file.is_file():
            jellyfin_accounts.report(
                _COMMAND,
                Level.WARNING,
                f"users/{name}.yml not found, skipping library declarations for "
                "this user.",
            )
            continue
        try:
            secrets = decrypt(secret_file)
        except OSError as error:
            jellyfin_accounts.report(
                _COMMAND,
                Level.WARNING,
                f"failed to decrypt {secret_file}, skipping library declarations "
                f"for {name}: {error}",
            )
            continue
        credentials.extend(_credentials(credentials_of_user, secrets))
        declared.extend(_libraries(name, libraries_of_user, home_dir))
    return tuple(declared), tuple(credentials)


def _declared(
    record: Mapping[str, JSON],
) -> tuple[Sequence[Mapping[str, JSON]], Sequence[Mapping[str, JSON]]]:
    """Return the ``libraries`` and ``accounts`` a registry record declares."""
    jellyfin = record.get("jellyfin")
    if not isinstance(jellyfin, dict):
        return (), ()
    values = jellyfin_accounts.as_object(jellyfin)
    return _entries(values.get("libraries")), _entries(values.get("accounts"))


def _entries(value: JSON) -> Sequence[Mapping[str, JSON]]:
    """Return the object entries of ``value``, dropping everything else."""
    if not isinstance(value, list):
        return ()
    return tuple(
        jellyfin_accounts.as_object(item)
        for item in cast("Sequence[JSON]", value)
        if isinstance(item, dict)
    )


def _credentials(
    declared: Sequence[Mapping[str, JSON]], secrets: Mapping[str, JSON]
) -> tuple[jellyfin_accounts.Credentials, ...]:
    """Resolve the account declarations into login pairs."""
    resolved: list[jellyfin_accounts.Credentials] = []
    for declaration in declared:
        username_key = declaration.get("usernameSecretKey")
        password_key = declaration.get("passwordSecretKey")
        if not isinstance(username_key, str) or not isinstance(password_key, str):
            continue
        username = secrets.get(username_key)
        password = secrets.get(password_key)
        if isinstance(username, str) and isinstance(password, str):
            resolved.append(
                jellyfin_accounts.Credentials(
                    username=username,
                    password=password,
                    is_admin=declaration.get("isAdmin") is True,
                )
            )
    return tuple(resolved)


def _libraries(
    owner: str, declared: Sequence[Mapping[str, JSON]], home: Path
) -> tuple[Library, ...]:
    """Resolve the library declarations against one user's home directory."""
    resolved: list[Library] = []
    for declaration in declared:
        name = declaration.get("name")
        if not isinstance(name, str) or not name:
            jellyfin_accounts.report(
                _COMMAND,
                Level.WARNING,
                f"library declaration for user '{owner}' has no name, skipping.",
            )
            continue
        paths = tuple(_path(path, home) for path in _strings(declaration.get("paths")))
        options = declaration.get("options")
        resolved.append(
            Library(
                owner=owner,
                name=name,
                collection_type=_text(declaration.get("collectionType")),
                paths=paths,
                options=jellyfin_accounts.as_object(options)
                if isinstance(options, dict)
                else {},
            )
        )
    return tuple(resolved)


def _path(declared: str, home: Path) -> str:
    """Resolve a leading ``~`` against ``home``, keeping every other path."""
    if declared.startswith(("~/", "~\\")):
        return str(home / declared[2:])
    return declared


def _report(level: Level | None, message: str) -> None:
    """Write one console line for ``message`` at ``level``."""
    output.emit(
        _COMMAND,
        message,
        level=level,
        palette=output.palette(),
        stdout=sys.stdout,
        stderr=sys.stderr,
    )
