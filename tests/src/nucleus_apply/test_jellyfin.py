"""Tests for the POSIX Jellyfin convergence: the registry, the secrets, the API."""

import json
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Mapping, Sequence
from email.message import Message
from pathlib import Path
from typing import Self, cast

import pytest

from nucleus.core import process, stream
from nucleus.core.identity import Identity
from nucleus.core.jsonio import JSON
from nucleus.core.progress import Progress
from nucleus_apply import console, jellyfin, jellyfin_accounts

"""Public API of this module (empty)."""
__all__: tuple[str, ...] = ()

"""The identity every request this host makes carries."""
_CLIENT = 'MediaBrowser Client="nucleus apply", DeviceId="posix-apply"'

"""The repository root, from this file's location."""
_REPO_ROOT = Path(__file__).resolve().parents[3]

"""One valid Jellyfin password reset pin document."""
_PIN: dict[str, object] = {
    "Pin": "A1-B2-C3-D4",
    "UserName": "poly",
    "ExpirationDate": "2099-01-01T00:00:00Z",
}

"""Each host manual and the Jellyfin data root it names."""
_MANUALS = {
    "MacBook": ("src/nucleus_macos/host/MANUAL.md", "/Users/Shared/Jellyfin"),
    "NixOS": ("src/nucleus_nixos/host/MANUAL.md", "/var/lib/jellyfin"),
    "Windows": ("src/nucleus_windows/host/MANUAL.md", "%ProgramData%\\Jellyfin"),
}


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
            return 200, {"StartupWizardCompleted": True}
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
        path = "/" + target.split("/", 3)[3]
        server.urls.append(target)
        server.authorizations.append(request.get_header("Authorization") or "")
        if bool(data):
            server.bodies.append(cast("Mapping[str, object]", json.loads(data)))
        token = ""
        authorization = request.get_header("Authorization") or ""
        if "Token=" in authorization:
            token = authorization.split("Token=", 1)[1]
        status, payload = server.reply(
            request.get_method() or "GET",
            path,
            json.loads(data) if bool(data) else None,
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
    services = root / "src" / "nucleus_svc"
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

    def secret(
        _root: Path, secret_file: Path, _sops: str, **kwargs: object
    ) -> Mapping[str, JSON]:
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
    """A host without ``sops`` cannot read the credentials and says what to install."""
    monkeypatch.setattr(jellyfin.shutil, "which", lambda name: None)
    server = _Jellyfin()
    _patched(monkeypatch, server)
    jellyfin.sync(_checkout(tmp_path), wait=lambda _s: None)
    assert (
        "Jellyfin: sops not found in PATH, install sops to sync Jellyfin"
        in capsys.readouterr().out
    )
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

    def undecryptable(**_options: object) -> str:
        """Fail the way an exhausted identity chain does."""
        raise jellyfin.sops.SopsError("unable to decrypt")

    monkeypatch.setattr(jellyfin.sops, "decrypt", undecryptable)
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

    def not_an_object(**_options: object) -> str:
        """Decrypt into a payload the registry cannot index into."""
        return "[]"

    monkeypatch.setattr(jellyfin.sops, "decrypt", not_an_object)
    server = _Jellyfin()
    _patched(monkeypatch, server)
    jellyfin.sync(_checkout(tmp_path), wait=lambda _s: None)
    assert "failed to decrypt" in capsys.readouterr().err
    assert server.calls == []


def test_the_secret_comes_from_the_shared_decryptor(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The identity chain, not a bare sops call, produces the credentials."""
    calls: list[tuple[Path, Path, str]] = []

    def decrypted(
        *, secret_file: Path, repo_root: Path, sops: str, **kwargs: object
    ) -> str:
        """Record the delegation and return the declared secret pair."""
        calls.append((secret_file, repo_root, sops))
        return '{"jellyfin_username": "poly", "jellyfin_password": "secret"}'

    monkeypatch.setattr(jellyfin.env, "host_name", lambda: "MacBook")
    monkeypatch.setattr(jellyfin.shutil, "which", lambda name: "/usr/bin/sops")
    monkeypatch.setattr(jellyfin.sops, "decrypt", decrypted)
    server = _Jellyfin()
    _patched(monkeypatch, server)
    root = _checkout(tmp_path)
    jellyfin.sync(root, wait=lambda _s: None)
    assert calls == [
        (root / "src" / "secrets" / "users" / "poly.yml", root, "/usr/bin/sops")
    ]
    created = next(
        body for body in server.bodies if "Password" in body and "Name" in body
    )
    assert created["Password"] == "secret"


def test_an_account_that_cannot_sign_in_reports_the_reset_failure(
    tmp_path: Path, secrets: list[Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A completed server resets a declared admin and reports a failed reset.

    The server reports a finished startup wizard, so the declared administrator
    is reset through the PIN flow and the refused request names the user.
    """
    server = _Jellyfin()
    server.authenticates = 401
    _patched(monkeypatch, server)
    with pytest.raises(
        console.ApplyError, match="cannot reset the Jellyfin password for poly"
    ) as raised:
        jellyfin.sync(_checkout(tmp_path), wait=lambda _s: None)
    assert "secret" not in str(raised.value)
    assert not [call for call in server.calls if call[1].startswith("/Library")]


def test_the_host_data_roots_are_pinned() -> None:
    """The POSIX hosts read Jellyfin pins from their own state roots."""
    assert jellyfin.data_root("MacBook") == Path("/Users/Shared/Jellyfin")
    assert jellyfin.data_root("NixOS") == Path("/var/lib/jellyfin")
    with pytest.raises(jellyfin_accounts.JellyfinError, match="no Jellyfin data"):
        jellyfin.data_root("Windows")


def test_the_password_reset_roots_come_from_the_host() -> None:
    """Each host reset carries its own data root."""
    assert jellyfin.password_reset("MacBook").roots == (Path("/Users/Shared/Jellyfin"),)
    assert jellyfin.password_reset("NixOS").roots == (Path("/var/lib/jellyfin"),)


def test_the_posix_reader_rejects_a_path_outside_the_root(
    tmp_path: Path,
) -> None:
    """A pin path outside the data root never reaches the filesystem."""
    root = tmp_path / "Jellyfin"
    reader = jellyfin.pin_reader(root)
    with pytest.raises(ValueError, match="outside the Jellyfin data directory"):
        reader(tmp_path / "other.json")


@pytest.mark.parametrize(
    ("host", "outside"),
    [
        ("MacBook", Path("/etc/passwd")),
        ("NixOS", Path("/tmp/passwordreset.POLY.json")),
    ],
)
def test_each_posix_host_reset_reader_rejects_a_path_outside_its_root(
    host: str, outside: Path
) -> None:
    """Each host reset refuses a pin path outside its own data root."""
    reset = jellyfin.password_reset(host)
    with pytest.raises(ValueError, match="outside the Jellyfin data directory"):
        reset.reader(outside)


def test_the_posix_reader_reads_a_pin_file_directly_without_sudo(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A readable pin file needs no elevated call."""
    root = tmp_path / "Jellyfin"
    pin_file = root / "data" / "passwordreset.POLY.json"
    pin_file.parent.mkdir(parents=True)
    pin_file.write_text(json.dumps(_PIN), encoding="utf-8")
    called: list[object] = []

    def fake_run(argv: object, **options: object) -> process.Completed:
        """Record any elevated call the reader should not make."""
        called.append((argv, options))
        return process.Completed(argv=(), returncode=0, stdout="", stderr="")

    monkeypatch.setattr(jellyfin.stream, "run", fake_run)
    reader = jellyfin.pin_reader(root, ("sudo", "-n"))
    assert reader(pin_file) == _PIN
    assert called == []


def test_the_posix_reader_uses_sudo_only_after_a_permission_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A denied direct read falls back to the hidden elevated read."""
    root = tmp_path / "Jellyfin"
    pin_file = root / "data" / "passwordreset.POLY.json"
    seen: list[tuple[tuple[str, ...], dict[str, object]]] = []

    def denied(_path: Path) -> str:
        """Fail the direct read the way host permissions do."""
        raise PermissionError(str(_path))

    def fake_run(argv: tuple[str, ...], **options: object) -> process.Completed:
        """Answer the elevated read with the pin document."""
        seen.append((tuple(argv), options))
        return process.Completed(
            argv=tuple(argv),
            returncode=0,
            stdout=json.dumps(_PIN),
            stderr="",
        )

    monkeypatch.setattr(jellyfin, "_read_text", denied)
    monkeypatch.setattr(jellyfin.stream, "run", fake_run)
    report = stream.Report(frozenset({"post-apply"}), tmp_path / "apply.log")
    progress = Progress(Identity("post-apply", "post-apply"), interval=60.0)
    reader = jellyfin.pin_reader(
        root,
        ("sudo", "-n"),
        report=report,
        stage="post-apply",
        progress=progress,
    )
    assert reader(pin_file) == _PIN
    assert len(seen) == 1
    argv, options = seen[0]
    assert argv == ("sudo", "-n", "cat", str(pin_file))
    assert options["display"] is stream.Display.HIDDEN
    assert options["reason"] is stream.HiddenReason.SECRET
    assert options["label"] == "Jellyfin"
    assert options["report"] is report
    assert options["stage"] == "post-apply"
    assert options["progress"] is progress


def test_the_posix_reader_without_a_prefix_keeps_the_permission_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A denied read with no apply prefix is reported, never silently skipped."""
    root = tmp_path / "Jellyfin"
    pin_file = root / "data" / "passwordreset.POLY.json"

    def denied(_path: Path) -> str:
        """Fail the direct read the way host permissions do."""
        raise PermissionError(str(_path))

    monkeypatch.setattr(jellyfin, "_read_text", denied)
    reader = jellyfin.pin_reader(root)
    with pytest.raises(PermissionError):
        reader(pin_file)


def test_the_sync_threads_the_apply_prefix_and_reset_to_both_passes(
    tmp_path: Path, secrets: list[Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The host reset and apply sudo prefix reach account and library passes."""
    seen: list[object] = []
    real_admin = jellyfin_accounts.admin_token

    def capture(
        server: jellyfin_accounts.Server,
        accounts: Sequence[jellyfin_accounts.Account | jellyfin_accounts.Credentials],
        wait: object,
        *,
        reset: jellyfin_accounts.PasswordReset | None = None,
    ) -> str:
        """Record the reset each pass hands the admin token lookup."""
        del wait
        seen.append(reset)
        return real_admin(server, accounts, lambda _s: None, reset=reset)

    server = _Jellyfin()
    _patched(monkeypatch, server)
    monkeypatch.setattr(jellyfin_accounts, "admin_token", capture)
    jellyfin.sync(_checkout(tmp_path), sudo_prefix=("sudo", "-n"), wait=lambda _s: None)
    assert len(seen) == 2
    assert all(
        isinstance(entry, jellyfin_accounts.PasswordReset)
        and entry.roots == (Path("/Users/Shared/Jellyfin"),)
        for entry in seen
    )


def test_the_host_manuals_document_the_jellyfin_data_directory_recovery() -> None:
    """Every host manual names the Jellyfin data root and its human recovery act."""
    for host, (relative, root) in _MANUALS.items():
        text = (_REPO_ROOT / relative).read_text(encoding="utf-8")
        assert root in text, host
        assert "PIN file" in text, host
        assert "re-run `nucleus apply`" in text, host
        assert "admin sign-in failing" not in text, host
        assert "system.xml" not in text, host
        assert "setup wizard" not in text.lower(), host
