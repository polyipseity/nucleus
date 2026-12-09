"""Tests for the POSIX Jellyfin convergence: the registry, the secrets, the API."""

import json
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Mapping
from email.message import Message
from pathlib import Path
from typing import cast

import pytest

from nucleus.core import process
from nucleus.core.jsonio import JSON
from nucleus_apply import console, jellyfin

"""Public API of this module (empty)."""
__all__: tuple[str, ...] = ()

"""The identity every request this host makes carries."""
_CLIENT = 'MediaBrowser Client="nucleus-apply", DeviceId="posix-apply"'


class _Jellyfin:
    """A Jellyfin API double that records what the two passes asked for."""

    def __init__(self) -> None:
        """Start with no users, no folders, and a server that accepts logins."""
        self.calls: list[tuple[str, str]] = []
        self.authorizations: list[str] = []
        self.urls: list[str] = []
        self.bodies: list[Mapping[str, object]] = []
        self.users: list[dict[str, object]] = []
        self.folders: list[dict[str, object]] = []
        self.authenticates = 200

    def reply(
        self, method: str, path: str, body: object, token: str
    ) -> tuple[int, object]:
        """Answer one call the way the server would."""
        self.calls.append((method, path))
        if path == "/System/Info/Public":
            return 200, {}
        if path == "/Users/AuthenticateByName":
            if self.authenticates != 200:
                return self.authenticates, {}
            return 200, {"AccessToken": "token"}
        if path == "/Users/Me":
            return 200, {"Policy": {"IsAdministrator": True}}
        if path == "/Users":
            return 200, tuple(self.users)
        if path == "/Users/New":
            created = {"Id": str(len(self.users) + 1), "Name": _field(body, "Name")}
            self.users.append(created)
            return 200, created
        if path.startswith("/Users/") and path.endswith("/Policy"):
            return 204, None
        if path.startswith("/Users/Password"):
            return 204, None
        if path.startswith("/Users/"):
            return 200, {"Policy": {"IsAdministrator": False}}
        if path == "/Library/VirtualFolders":
            return 200, tuple(self.folders)
        if path.startswith("/Library/VirtualFolders?"):
            self.folders.append(
                {"Name": "created", "ItemId": "1", "LibraryOptions": {}}
            )
            return 204, None
        if path == "/Library/VirtualFolders/LibraryOptions":
            return 204, None
        if path == "/Library/Refresh":
            return 204, None
        return 404, None


def _field(body: object, key: str) -> object:
    """Return ``key`` from a request body, or ``None``."""
    return cast("Mapping[str, object]", body)[key] if isinstance(body, dict) else None


def _patched(monkeypatch: pytest.MonkeyPatch, server: _Jellyfin) -> None:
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

        def __enter__(self) -> "_Response":
            """Enter the response."""
            return self

        def __exit__(self, *_args: object) -> None:
            """Leave the response."""

    def urlopen(
        request: urllib.request.Request, data: bytes | None = None, **_options: object
    ) -> _Response:
        """Answer the request from the double."""
        target = request.full_url
        path = "/" + target.split("/", 3)[3]
        server.urls.append(target)
        server.authorizations.append(request.get_header("Authorization") or "")
        if data:
            server.bodies.append(cast("Mapping[str, object]", json.loads(data)))
        token = ""
        authorization = request.get_header("Authorization") or ""
        if "Token=" in authorization:
            token = authorization.split("Token=", 1)[1]
        status, payload = server.reply(
            request.get_method() or "GET",
            path,
            json.loads(data) if data else None,
            token,
        )
        if status >= 400:
            raise urllib.error.HTTPError(target, status, "", Message(), None)
        return _Response(status, payload)

    monkeypatch.setattr(urllib.request, "urlopen", urlopen)


def _checkout(tmp_path: Path, *, accounts: bool = True, libraries: bool = True) -> Path:
    """Return a checkout whose one user declares the accounts and libraries asked for.

    ``homeDirectory`` carries every host key, because the assembly resolves the
    one this host reports.
    """
    root = tmp_path / "checkout"
    user = root / "src" / "users" / "poly"
    user.mkdir(parents=True)
    profile: dict[str, object] = {
        "homeDirectory": {
            "MacBook": str(tmp_path / "home"),
            "NixOS": str(tmp_path / "home"),
            "Windows": str(tmp_path / "home"),
        },
        "isPrimary": True,
    }
    (user / "profile.json").write_text(json.dumps(profile), encoding="utf-8")
    declaration: dict[str, object] = {
        "accounts": (
            [
                {
                    "id": "poly",
                    "isAdmin": True,
                    "usernameSecretKey": "jellyfin_username",
                    "passwordSecretKey": "jellyfin_password",
                }
            ]
            if accounts
            else []
        ),
        "libraries": (
            [
                {
                    "collectionType": "musicvideos",
                    "name": "music videos",
                    "options": {"enabled": True},
                    "paths": ["~/media/music videos"],
                }
            ]
            if libraries
            else []
        ),
    }
    (user / "jellyfin.json").write_text(json.dumps(declaration), encoding="utf-8")
    secrets = root / "src" / "secrets" / "users"
    secrets.mkdir(parents=True)
    (secrets / "poly.yml").write_text("{}\n", encoding="utf-8")
    services = root / "src" / "modules"
    services.mkdir(parents=True)
    (services / "services.json").write_text(
        json.dumps(
            {"jellyfin": {"network": {"http": {"host": "127.0.0.1", "port": 9999}}}}
        ),
        encoding="utf-8",
    )
    return root


@pytest.fixture(name="secrets")
def fixture_secrets(monkeypatch: pytest.MonkeyPatch) -> list[Path]:
    """Replace the identity chain with a fake that returns one decrypted pair."""
    decrypted: list[Path] = []

    def secret(_root: Path, secret_file: Path, _sops: str) -> Mapping[str, JSON]:
        """Return the one secret pair the declaration names."""
        decrypted.append(secret_file)
        return {"jellyfin_username": "poly", "jellyfin_password": "secret"}

    monkeypatch.setattr(jellyfin, "_secret", secret)
    monkeypatch.setattr(jellyfin.env, "host_name", lambda: "MacBook")
    monkeypatch.setattr(jellyfin.shutil, "which", lambda name: "/usr/bin/sops")
    return decrypted


def test_a_checkout_without_users_declares_nothing(
    tmp_path: Path, secrets: list[Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A checkout with no registry declares nothing, so nothing is decrypted."""
    server = _Jellyfin()
    _patched(monkeypatch, server)
    jellyfin.sync(tmp_path, wait=lambda _s: None)
    assert server.calls == []
    assert secrets == []


def test_a_missing_sops_skips_the_sync(
    tmp_path: Path,
    secrets: list[Path],
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A host without ``sops`` cannot read the credentials, so the step skips."""
    monkeypatch.setattr(jellyfin.shutil, "which", lambda name: None)
    server = _Jellyfin()
    _patched(monkeypatch, server)
    jellyfin.sync(_checkout(tmp_path), wait=lambda _s: None)
    assert "jellyfin: sops is not available; skipping sync" in capsys.readouterr().out
    assert server.calls == []
    assert secrets == []


def test_the_declared_account_and_library_converge(
    tmp_path: Path, secrets: list[Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The account is created first, then the library, at the declared paths."""
    server = _Jellyfin()
    _patched(monkeypatch, server)
    jellyfin.sync(_checkout(tmp_path), wait=lambda _s: None)
    created = next(
        body for body in server.bodies if "Password" in body and "Name" in body
    )
    assert created["Name"] == "poly"
    assert created["Password"] == "secret"
    library = next(call for call in server.calls if "?" in call[1])
    declared = str(tmp_path / "home" / "media" / "music videos")
    assert "name=music+videos" in library[1]
    assert f"paths={urllib.parse.quote_plus(declared)}" in library[1]
    account_position = next(
        index for index, call in enumerate(server.calls) if call[1] == "/Users/New"
    )
    library_position = next(
        index
        for index, call in enumerate(server.calls)
        if call[1].startswith("/Library/VirtualFolders?")
    )
    assert account_position < library_position
    assert secrets == [tmp_path / "checkout" / "src" / "secrets" / "users" / "poly.yml"]


def test_the_client_identity_names_this_host(
    tmp_path: Path, secrets: list[Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every request reports the POSIX client, never the Windows one."""
    server = _Jellyfin()
    _patched(monkeypatch, server)
    jellyfin.sync(_checkout(tmp_path), wait=lambda _s: None)
    assert server.authorizations
    assert all(
        authorization.startswith(_CLIENT) for authorization in server.authorizations
    )


def test_the_api_root_comes_from_the_service_registry(
    tmp_path: Path, secrets: list[Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The declared port, not a hard-coded one, is the endpoint."""
    server = _Jellyfin()
    _patched(monkeypatch, server)
    jellyfin.sync(_checkout(tmp_path), wait=lambda _s: None)
    assert server.urls
    assert all(url.startswith("http://127.0.0.1:9999/") for url in server.urls)


def test_each_secret_file_is_decrypted_once(
    tmp_path: Path, secrets: list[Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The account pass and the library pass share one decryption."""
    _patched(monkeypatch, _Jellyfin())
    jellyfin.sync(_checkout(tmp_path), wait=lambda _s: None)
    assert len(secrets) == 1


def test_an_undecryptable_secret_is_skipped(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A secret no identity can decrypt is reported, and nothing is sent."""
    monkeypatch.setattr(jellyfin.env, "host_name", lambda: "MacBook")
    monkeypatch.setattr(jellyfin.shutil, "which", lambda name: "/usr/bin/sops")
    monkeypatch.setattr(jellyfin.process, "run", _failed_decryption)
    server = _Jellyfin()
    _patched(monkeypatch, server)
    jellyfin.sync(_checkout(tmp_path), wait=lambda _s: None)
    assert "failed to decrypt" in capsys.readouterr().err
    assert server.calls == []


def test_a_secret_that_is_not_an_object_is_skipped(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A decrypted payload no key can be read from is reported, not indexed."""
    monkeypatch.setattr(jellyfin.env, "host_name", lambda: "MacBook")
    monkeypatch.setattr(jellyfin.shutil, "which", lambda name: "/usr/bin/sops")
    monkeypatch.setattr(jellyfin.process, "run", _list_decryption)
    server = _Jellyfin()
    _patched(monkeypatch, server)
    jellyfin.sync(_checkout(tmp_path), wait=lambda _s: None)
    assert "failed to decrypt" in capsys.readouterr().err
    assert server.calls == []


def test_the_secret_comes_from_the_shared_decryptor(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The identity chain, not a bare sops call, produces the credentials."""
    calls: list[tuple[str, ...]] = []

    def decrypted(argv: object, **_options: object) -> process.Completed:
        """Record the child and return the declared secret pair."""
        command = tuple(cast("tuple[str, ...]", argv))
        calls.append(command)
        return process.Completed(
            argv=command,
            returncode=0,
            stdout='{"jellyfin_username": "poly", "jellyfin_password": "secret"}',
            stderr="",
        )

    monkeypatch.setattr(jellyfin.env, "host_name", lambda: "MacBook")
    monkeypatch.setattr(jellyfin.shutil, "which", lambda name: "/usr/bin/sops")
    monkeypatch.setattr(jellyfin.process, "run", decrypted)
    server = _Jellyfin()
    _patched(monkeypatch, server)
    jellyfin.sync(_checkout(tmp_path), wait=lambda _s: None)
    assert calls[0][0].endswith("decrypt-sops.sh")
    assert calls[0][-2:] == ("--sops-bin", "/usr/bin/sops")
    created = next(
        body for body in server.bodies if "Password" in body and "Name" in body
    )
    assert created["Password"] == "secret"


def _failed_decryption(argv: object, **_options: object) -> process.Completed:
    """Fail every decryption the way an exhausted identity chain does."""
    return process.Completed(
        argv=tuple(cast("tuple[str, ...]", argv)),
        returncode=1,
        stdout="",
        stderr="unable to decrypt",
    )


def _list_decryption(argv: object, **_options: object) -> process.Completed:
    """Decrypt into a payload the registry cannot index into."""
    return process.Completed(
        argv=tuple(cast("tuple[str, ...]", argv)),
        returncode=0,
        stdout="[]",
        stderr="",
    )


def test_no_administrator_is_an_error(
    tmp_path: Path, secrets: list[Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A declared account that cannot administer stops the step before libraries."""
    server = _Jellyfin()
    server.authenticates = 401
    _patched(monkeypatch, server)
    with pytest.raises(console.ApplyError, match="no admin Jellyfin"):
        jellyfin.sync(_checkout(tmp_path), wait=lambda _s: None)
    assert not [call for call in server.calls if call[1].startswith("/Library")]
