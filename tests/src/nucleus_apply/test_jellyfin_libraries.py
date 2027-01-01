"""Tests for the Jellyfin library convergence."""

import json
import pathlib
import urllib.error
import urllib.request
from collections.abc import Mapping, Sequence
from email.message import Message
from typing import Self, cast

import pytest

from nucleus.core.jsonio import JSON
from nucleus_apply import jellyfin_accounts, jellyfin_libraries

"""Public API of this module."""
__all__: tuple[str, ...] = ()

"""One admin login that reaches the server."""
_CREDENTIALS = jellyfin_accounts.Credentials(username="admin", password="admin")

"""A library declaration carrying every option the payload writes."""
_OPTIONS: Mapping[str, JSON] = {
    "enabled": True,
    "enableRealtimeMonitor": True,
    "enableEmbeddedTitles": False,
    "allowEmbeddedSubtitles": "AllowAll",
    "saveLocalMetadata": False,
    "imageFetchers": ["TheMovieDb"],
    "imageOptions": {
        "Backdrop": {"limit": 1, "minWidth": 1280},
        "Logo": {"limit": 0},
    },
}


class _Server:
    """A Jellyfin API double for the virtual-folder endpoints."""

    def __init__(self) -> None:
        """Start with an admin who can log in and no virtual folders."""
        self.calls: list[tuple[str, str]] = []
        self.folders: list[dict[str, object]] = []
        self.create_status = 204
        self.list_status = 200
        self.update_status = 204
        self.bodies: list[dict[str, object]] = []

    def reply(self, method: str, path: str) -> tuple[int, object]:
        """Answer one call the way the server would."""
        self.calls.append((method, path))
        if path == "/System/Info/Public":
            return 200, {}
        if path == "/Users/AuthenticateByName":
            return 200, {"AccessToken": "token"}
        if path == "/Users/Me":
            return 200, {"Policy": {"IsAdministrator": True}}
        if path == "/Library/VirtualFolders":
            return self.list_status, tuple(self.folders)
        if path.startswith("/Library/VirtualFolders?"):
            if self.create_status != 204:
                return self.create_status, None
            self.folders.append(
                {"Name": "created", "ItemId": "new", "LibraryOptions": {}}
            )
            return 204, None
        if path == "/Library/VirtualFolders/LibraryOptions":
            return self.update_status, None
        if path == "/Library/Refresh":
            return 204, None
        return 404, None


def _patched(monkeypatch: pytest.MonkeyPatch, server: _Server) -> None:
    """Route every API call at ``server``."""

    class _Response:
        """One canned API answer."""

        def __init__(self, status: int, payload: object) -> None:
            """Hold one canned answer."""
            self.status = status
            self._payload = payload

        def read(self) -> bytes:
            """Return the body bytes."""
            return (
                json.dumps(self._payload).encode() if self._payload is not None else b""
            )

        def __enter__(self) -> Self:
            """Enter the response."""
            return self

        def __exit__(self, *_args: object) -> None:
            """Leave the response."""

    def urlopen(
        request: urllib.request.Request, data: bytes | None = None, **_options: object
    ) -> _Response:
        """Answer the request from the double."""
        target = request.full_url
        path = "/" + target.split("/", 3)[3] if target.count("/") > 3 else "/"
        if bool(data):
            server.bodies.append(cast("dict[str, object]", json.loads(data)))
        status, payload = server.reply(request.get_method() or "GET", path)
        if status >= 400:
            raise urllib.error.HTTPError(target, status, "", Message(), None)
        return _Response(status, payload)

    monkeypatch.setattr(urllib.request, "urlopen", urlopen)


def _library(
    name: str = "Movies",
    *,
    owner: str = "poly",
    collection_type: str = "movies",
) -> jellyfin_libraries.Library:
    """Return one declared library."""
    return jellyfin_libraries.Library(
        owner=owner,
        name=name,
        collection_type=collection_type,
        paths=("/media/movies",),
        options=_OPTIONS,
    )


def _server() -> jellyfin_accounts.Server:
    """Return a server whose waits happen instantly."""
    return jellyfin_accounts.Server(
        base_url="http://127.0.0.1:8096", ready_timeout=1, poll=lambda _s: None
    )


def test_no_libraries_means_no_requests(monkeypatch: pytest.MonkeyPatch) -> None:
    """Nothing declared touches the API."""
    server = _Server()
    _patched(monkeypatch, server)
    assert (
        jellyfin_libraries.provision_libraries(
            _server(), (), (_CREDENTIALS,), wait=lambda _s: None
        )
        == ()
    )
    assert server.calls == []


def test_a_missing_library_is_created(monkeypatch: pytest.MonkeyPatch) -> None:
    """Creation carries the paths, the type and the options."""
    server = _Server()
    _patched(monkeypatch, server)
    library = _library()
    assert jellyfin_libraries.provision_libraries(
        _server(), (library,), (_CREDENTIALS,), wait=lambda _s: None
    ) == (library,)
    created = next(
        call for call in server.calls if call[1].startswith("/Library/VirtualFolders?")
    )
    assert "name=Movies" in created[1]
    assert "collectionType=movies" in created[1]
    assert "paths=%2Fmedia%2Fmovies" in created[1]
    body = server.bodies[-1]
    assert body["Paths"] == ["/media/movies"]
    assert body["RefreshLibrary"] is True


def test_the_payload_carries_every_declared_option(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The option shape is Jellyfin's LibraryOptions, not the declaration's names."""
    server = _Server()
    _patched(monkeypatch, server)
    jellyfin_libraries.provision_libraries(
        _server(), (_library(),), (_CREDENTIALS,), wait=lambda _s: None
    )
    options = cast("Mapping[str, object]", server.bodies[-1]["LibraryOptions"])
    assert options["Enabled"] is True
    assert options["AllowEmbeddedSubtitles"] == "AllowAll"
    assert options["EnableEmbeddedTitles"] is False
    assert options["MetadataSavers"] == []
    type_option = cast("list[Mapping[str, object]]", options["TypeOptions"])[0]
    assert type_option["Type"] == "MusicVideo"
    assert type_option["ImageFetchers"] == ["TheMovieDb"]
    assert type_option["MetadataFetchers"] == []
    assert type_option["ImageOptions"] == [
        {"Type": "Backdrop", "Limit": 1, "MinWidth": 1280},
        {"Type": "Logo", "Limit": 0},
    ]


def test_matching_options_are_not_rewritten(monkeypatch: pytest.MonkeyPatch) -> None:
    """Idempotency: the server's own echo of what was written compares equal."""
    server = _Server()
    _patched(monkeypatch, server)
    jellyfin_libraries.provision_libraries(
        _server(), (_library(),), (_CREDENTIALS,), wait=lambda _s: None
    )
    desired = cast("Mapping[str, JSON]", server.bodies[-1]["LibraryOptions"])
    server.folders = [{"Name": "Movies", "ItemId": "1", "LibraryOptions": desired}]
    server.calls.clear()
    assert jellyfin_libraries.provision_libraries(
        _server(), (_library(),), (_CREDENTIALS,), wait=lambda _s: None
    ) == (_library(),)
    assert not [call for call in server.calls if call[1].endswith("/LibraryOptions")]


def test_different_options_are_updated(monkeypatch: pytest.MonkeyPatch) -> None:
    """A changed option rewrites only the options, keyed by the item id."""
    server = _Server()
    _patched(monkeypatch, server)
    server.folders = [
        {
            "Name": "Movies",
            "ItemId": "42",
            "LibraryOptions": {"Enabled": False, "TypeOptions": []},
        }
    ]
    jellyfin_libraries.provision_libraries(
        _server(), (_library(),), (_CREDENTIALS,), wait=lambda _s: None
    )
    assert server.bodies[-1]["Id"] == "42"
    assert ("POST", "/Library/VirtualFolders/LibraryOptions") in server.calls


def test_an_absent_option_that_defaults_to_true_stays_on(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Declaring neither ``enabled`` nor a chapter option leaves both on."""
    server = _Server()
    _patched(monkeypatch, server)
    bare = jellyfin_libraries.Library(
        owner="poly",
        name="Movies",
        collection_type="movies",
        paths=("/media/movies",),
        options={},
    )
    jellyfin_libraries.provision_libraries(
        _server(), (bare,), (_CREDENTIALS,), wait=lambda _s: None
    )
    options = cast("Mapping[str, object]", server.bodies[-1]["LibraryOptions"])
    assert options["Enabled"] is True
    assert options["EnableChapterImageExtraction"] is True


def test_an_explicitly_disabled_option_stays_off(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An explicit false is neither replaced by the default nor re-enabled."""
    server = _Server()
    _patched(monkeypatch, server)
    off = jellyfin_libraries.Library(
        owner="poly",
        name="Movies",
        collection_type="movies",
        paths=("/media/movies",),
        options={"enabled": False},
    )
    jellyfin_libraries.provision_libraries(
        _server(), (off,), (_CREDENTIALS,), wait=lambda _s: None
    )
    options = cast("Mapping[str, object]", server.bodies[-1]["LibraryOptions"])
    assert options["Enabled"] is False


def test_a_duplicate_name_keeps_the_first(monkeypatch: pytest.MonkeyPatch) -> None:
    """Two users declaring the same library cannot race each other."""
    server = _Server()
    _patched(monkeypatch, server)
    first = _library(owner="poly")
    second = _library(owner="other", collection_type="music")
    converged = jellyfin_libraries.provision_libraries(
        _server(), (first, second), (_CREDENTIALS,), wait=lambda _s: None
    )
    assert converged == (first,)
    creates = [
        call for call in server.calls if call[1].startswith("/Library/VirtualFolders?")
    ]
    assert len(creates) == 1


def test_a_failing_create_is_reported(monkeypatch: pytest.MonkeyPatch) -> None:
    """The server's refusal is named, and the library counts as unconverged."""
    server = _Server()
    server.create_status = 400
    _patched(monkeypatch, server)
    assert (
        jellyfin_libraries.provision_libraries(
            _server(), (_library(),), (_CREDENTIALS,), wait=lambda _s: None
        )
        == ()
    )


def test_an_unreachable_server_is_skipped(monkeypatch: pytest.MonkeyPatch) -> None:
    """A host without Jellyfin does not fail the apply."""

    def unreachable(*_args: object, **_options: object) -> object:
        """Refuse every connection."""
        raise urllib.error.URLError("unreachable")

    monkeypatch.setattr(urllib.request, "urlopen", unreachable)
    assert (
        jellyfin_libraries.provision_libraries(
            _server(), (_library(),), (_CREDENTIALS,), wait=lambda _s: None
        )
        == ()
    )


def _repo(tmp_path: pathlib.Path) -> pathlib.Path:
    """Return a repository root whose one user has a secret file."""
    directory = tmp_path / "src" / "secrets" / "users"
    directory.mkdir(parents=True)
    (directory / "poly.yml").write_text("secrets: {}\n")
    return tmp_path


def _record(tmp_path: pathlib.Path) -> Mapping[str, JSON]:
    """Return one registry record declaring a library and an account."""
    record: dict[str, object] = {
        "name": "poly",
        "homeDirectory": str(tmp_path / "home"),
        "jellyfin": {
            "accounts": [
                {
                    "id": "admin",
                    "usernameSecretKey": "user",
                    "passwordSecretKey": "pw",
                }
            ],
            "libraries": [
                {
                    "name": "Movies",
                    "collectionType": "movies",
                    "paths": ["~/media", "/absolute"],
                    "options": {"enabled": True},
                }
            ],
        },
    }
    return cast("Mapping[str, JSON]", record)


def test_the_libraries_pass_hands_the_reset_to_the_admin_token(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The library pass forwards the host reset to the admin token lookup."""
    captured: list[jellyfin_accounts.PasswordReset | None] = []
    empty = cast("Mapping[str, JSON]", {})

    def fake_admin_token(
        server: jellyfin_accounts.Server,
        accounts: Sequence[object],
        wait: object,
        *,
        reset: jellyfin_accounts.PasswordReset | None = None,
    ) -> str:
        """Record the reset and answer a token without the API."""
        del server, accounts, wait
        captured.append(reset)
        return "token"

    monkeypatch.setattr(jellyfin_accounts, "admin_token", fake_admin_token)
    reset = jellyfin_accounts.PasswordReset(
        reader=lambda _path: empty, roots=(pathlib.Path("/Jellyfin"),)
    )
    server = _Server()
    _patched(monkeypatch, server)
    assert jellyfin_libraries.provision_libraries(
        _server(), (_library(),), (_CREDENTIALS,), wait=lambda _s: None, reset=reset
    ) == (_library(),)
    assert captured == [reset]


def test_a_declared_admin_reaches_the_library_credentials(
    tmp_path: pathlib.Path,
) -> None:
    """The library credentials carry the declaration's administrator flag."""
    record = _record(tmp_path)
    jellyfin = cast("Mapping[str, JSON]", record["jellyfin"])
    accounts = cast("list[dict[str, object]]", jellyfin["accounts"])
    accounts[0]["isAdmin"] = True
    _, credentials = jellyfin_libraries.libraries(
        (record,),
        _repo(tmp_path),
        decrypt=lambda _p: {"user": "admin", "pw": "admin"},
    )
    assert credentials == (
        jellyfin_accounts.Credentials(
            username="admin", password="admin", is_admin=True
        ),
    )


def test_tilde_paths_resolve_against_the_user_home(tmp_path: pathlib.Path) -> None:
    """`~` becomes that user's home directory, and absolute paths stay."""
    declared, credentials = jellyfin_libraries.libraries(
        (_record(tmp_path),),
        _repo(tmp_path),
        decrypt=lambda _p: {"user": "admin", "pw": "admin"},
    )
    assert declared[0].paths == (str(tmp_path / "home" / "media"), "/absolute")
    assert credentials == (_CREDENTIALS,)


def test_a_missing_secret_file_skips_the_user(tmp_path: pathlib.Path) -> None:
    """A user with no secret file contributes nothing."""
    directory = tmp_path / "src" / "secrets" / "users"
    directory.mkdir(parents=True)
    assert jellyfin_libraries.libraries(
        (_record(tmp_path),), tmp_path, decrypt=lambda _p: {}
    ) == ((), ())


def test_an_unnamed_library_is_reported(tmp_path: pathlib.Path) -> None:
    """A declaration without a name cannot be created, so it is skipped."""
    record = _record(tmp_path)
    jellyfin = cast("Mapping[str, JSON]", record["jellyfin"])
    cast("list[dict[str, object]]", jellyfin["libraries"]).append(
        {"collectionType": "movies", "paths": []}
    )
    declared, _credentials = jellyfin_libraries.libraries(
        (record,),
        _repo(tmp_path),
        decrypt=lambda _p: {"user": "admin", "pw": "admin"},
    )
    assert [library.name for library in declared] == ["Movies"]
