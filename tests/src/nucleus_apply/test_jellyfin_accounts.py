"""Tests for the Jellyfin account convergence."""

import json
import pathlib
import urllib.error
import urllib.request
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from email.message import Message
from typing import Self, cast

import pytest

from nucleus.core.jsonio import JSON
from nucleus_apply import jellyfin_accounts

"""Public API of this module."""
__all__: tuple[str, ...] = ()

"""One declared account, already resolved."""
_ACCOUNT = jellyfin_accounts.Account(
    owner="poly", id="primary", username="poly", password="secret"
)


class _Server:
    """A Jellyfin API double that records the calls it answered."""

    def __init__(self) -> None:
        """Start with no users, no tokens, and a reachable server."""
        self.calls: list[tuple[str, str, str]] = []
        self.payloads: list[tuple[str, object]] = []
        self.users: dict[str, dict[str, object]] = {}
        self.passwords: dict[str, str] = {}
        self.tokens: dict[str, str] = {}
        self.startup_open = False
        self.startup_user_status = 204
        self.ready = True
        self.public_status = 200
        self.me_status = 200
        self.me_policy = True
        self.listed = 200
        self.policy_updates = 0
        self.auth_status = 401
        self.forgot_status = 200
        self.pin_file: pathlib.Path | None = None
        self.pin_user: str | None = None
        self.pin_value = "A1-B2-C3-D4"
        self.redeem_status = 200
        self.redeem_success = True
        self.password_status = 204

    def add(self, name: str, password: str, *, is_admin: bool) -> None:
        """Add one existing account."""
        self.users[name] = {
            "Id": str(len(self.users) + 1),
            "Name": name,
            "IsAdministrator": is_admin,
        }
        self.passwords[name] = password

    def reply(
        self, method: str, path: str, body: object, token: str
    ) -> tuple[int, object]:
        """Answer one call the way the server would."""
        self.calls.append((method, path, token))
        self.payloads.append((path, body))
        if path == "/System/Info/Public":
            if not self.ready:
                return 0, None
            if self.public_status != 200:
                return self.public_status, None
            return 200, {"StartupWizardCompleted": not self.startup_open}
        if path == "/Users/AuthenticateByName":
            name = _field(body, "Username")
            if self.passwords.get(str(name)) != _field(body, "Pw"):
                return self.auth_status, {}
            token = f"token-{self.users[str(name)]['Id']}"
            self.tokens[token] = str(name)
            return 200, {"AccessToken": token}
        if path == "/Users/Me":
            name = self.tokens.get(token)
            if name is None:
                return 401, {}
            if self.me_status != 200:
                return self.me_status, {}
            if not self.me_policy:
                return 200, {}
            return 200, {
                "Policy": {"IsAdministrator": self.users[name]["IsAdministrator"]}
            }
        if path == "/Startup/User":
            if not self.startup_open:
                return 400, {}
            if self.startup_user_status != 204:
                return self.startup_user_status, {}
            self.add(
                str(_field(body, "Name")), str(_field(body, "Password")), is_admin=True
            )
            return 204, None
        if path == "/Startup/Complete":
            self.startup_open = False
            return 204, None
        if path == "/Users":
            return self.listed, tuple(self.users.values())
        if path == "/Users/ForgotPassword":
            if self.forgot_status != 200:
                return self.forgot_status, {}
            entered = str(_field(body, "EnteredUsername"))
            self.pin_user = entered if entered in self.users else None
            return 200, {
                "Action": 1,
                "PinFile": "" if self.pin_file is None else str(self.pin_file),
            }
        if path == "/Users/ForgotPassword/Pin":
            if self.redeem_status != 200:
                return self.redeem_status, {}
            pin = _field(body, "Pin")
            if (
                self.redeem_success
                and isinstance(pin, str)
                and pin == self.pin_value
                and self.pin_user is not None
            ):
                self.passwords[self.pin_user] = pin
                return 200, {"Success": True, "UsersReset": [self.pin_user]}
            return 200, {"Success": False, "UsersReset": []}
        if path == "/Users/New":
            name = str(_field(body, "Name"))
            self.add(name, str(_field(body, "Password")), is_admin=False)
            return 200, dict(self.users[name])
        if path.startswith("/Users/") and path.endswith("/Policy"):
            self.policy_updates += 1
            name = self._name(path)
            self.users[name]["IsAdministrator"] = _field(body, "IsAdministrator")
            return 204, None
        if path == "/Users/Password" or path.startswith("/Users/Password?"):
            if self.password_status != 204:
                return self.password_status, {}
            token_user = self.tokens.get(token)
            if token_user is None:
                return 403, {}
            has_user_id = path.startswith("/Users/Password?") and "userId=" in path
            target = (
                self._name("/Users/" + path.split("userId=", 1)[1].split("&", 1)[0])
                if has_user_id
                else token_user
            )
            is_admin = self.users[token_user]["IsAdministrator"] is True
            # WHY the condition: Jellyfin verifies CurrentPw for a non-admin or
            # an administrator updating its own account through userId.
            if (not is_admin or (has_user_id and token_user == target)) and _field(
                body, "CurrentPw"
            ) != self.passwords.get(target):
                return 403, {}
            self.passwords[target] = str(_field(body, "NewPw"))
            return 204, None
        if path.startswith("/Users/"):
            user = self.users[self._name(path)]
            # WHY the policy is nested: the detail endpoint returns UserDto,
            # where the flags live under Policy; only the list is flat.
            return 200, {**user, "Policy": {"IsAdministrator": user["IsAdministrator"]}}
        return 404, None

    def _name(self, path: str) -> str:
        """Return the user name behind a path that carries an id."""
        identifier = path.split("/")[2]
        return next(
            name for name, user in self.users.items() if user["Id"] == identifier
        )


def _field(body: object, key: str) -> object:
    """Return ``key`` from a request body, or ``None``."""
    return cast("Mapping[str, object]", body)[key] if isinstance(body, dict) else None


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
        path = "/" + target.split("/", 3)[3]
        body = json.loads(data) if bool(data) else None
        token = ""
        for header, value in request.header_items():
            if header.lower() == "authorization" and "Token=" in value:
                token = value.split("Token=", 1)[1]
        status, payload = server.reply(request.get_method() or "GET", path, body, token)
        if status == 0:
            raise urllib.error.URLError("unreachable")
        if status >= 400:
            raise urllib.error.HTTPError(target, status, "", Message(), None)
        return _Response(status, payload)

    monkeypatch.setattr(urllib.request, "urlopen", urlopen)


def _server() -> jellyfin_accounts.Server:
    """Return a server whose waits happen instantly."""
    return jellyfin_accounts.Server(
        base_url="http://127.0.0.1:8096", poll=lambda _s: None
    )


def _pin_document(
    *,
    pin: str = "A1-B2-C3-D4",
    username: str = "poly",
    expires: datetime | None = None,
) -> dict[str, object]:
    """Return one Jellyfin password reset pin document."""
    expiration = expires or datetime.now(UTC) + timedelta(minutes=30)
    stamp = expiration.astimezone(UTC).isoformat().replace("+00:00", "Z")
    return {"Pin": pin, "UserName": username, "ExpirationDate": stamp}


def _reset(root: pathlib.Path, document: object) -> jellyfin_accounts.PasswordReset:
    """Return a reset whose fake reader answers ``document``."""
    return jellyfin_accounts.PasswordReset(
        reader=lambda _path: cast("Mapping[str, JSON]", document),
        roots=(root,),
    )


def _stale_admin(server: _Server, root: pathlib.Path) -> jellyfin_accounts.Account:
    """Add one declared administrator with a stale password and a pin file."""
    server.add("poly", "stale", is_admin=True)
    server.pin_value = "A1-B2-C3-D4"
    server.pin_file = root / "data" / "passwordreset.POLY.json"
    return jellyfin_accounts.Account(
        owner="poly", id="primary", username="poly", password="secret", is_admin=True
    )


def _refuse(path: pathlib.Path) -> Mapping[str, JSON]:
    """Fail when the shared reset would read ``path``."""
    raise AssertionError(f"unexpected read of {path}")


def _missing(path: pathlib.Path) -> Mapping[str, JSON]:
    """Raise the missing pin file error for ``path``."""
    raise FileNotFoundError(str(path))


def _denied(path: pathlib.Path) -> Mapping[str, JSON]:
    """Raise the permission error for ``path``."""
    raise PermissionError(str(path))


def _assert_clean_error(error: jellyfin_accounts.JellyfinError, pin: str) -> None:
    """Assert the error names the user and carries no pin or secret text."""
    message = str(error)
    assert "poly" in message
    assert pin not in message
    assert "secret" not in message


def test_no_accounts_means_no_requests(monkeypatch: pytest.MonkeyPatch) -> None:
    """A host with nothing declared touches the API not at all."""
    server = _Server()
    _patched(monkeypatch, server)
    assert jellyfin_accounts.sync_accounts(_server(), (), wait=lambda _s: None) == ()
    assert server.calls == []


def test_an_unreachable_server_is_skipped(monkeypatch: pytest.MonkeyPatch) -> None:
    """A host that never enabled Jellyfin must not fail the apply."""
    server = _Server()
    server.ready = False
    _patched(monkeypatch, server)
    short = jellyfin_accounts.Server(
        base_url="http://127.0.0.1:8096", ready_timeout=2, poll=lambda _s: None
    )
    assert (
        jellyfin_accounts.sync_accounts(short, (_ACCOUNT,), wait=lambda _s: None) == ()
    )


def test_an_account_is_created_and_promoted(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A declared administrator is created and given the policy."""
    server = _Server()
    server.add("admin", "secret", is_admin=True)
    _patched(monkeypatch, server)
    admin = jellyfin_accounts.Account(
        owner="poly", id="admin", username="admin", password="secret", is_admin=True
    )
    converged = jellyfin_accounts.sync_accounts(
        _server(), (admin, _ACCOUNT), wait=lambda _s: None
    )
    assert converged == (admin, _ACCOUNT)
    assert "poly" in server.users
    # The account was created with the default policy and is declared non-admin,
    # so no policy write is needed.
    assert server.policy_updates == 0
    assert server.users["poly"]["IsAdministrator"] is False


def test_a_created_admin_is_promoted(monkeypatch: pytest.MonkeyPatch) -> None:
    """Creation never grants the policy, so a declared admin needs the write."""
    server = _Server()
    server.add("admin", "admin", is_admin=True)
    _patched(monkeypatch, server)
    admin_token = jellyfin_accounts.Account(
        owner="poly", id="admin", username="admin", password="admin", is_admin=True
    )
    promoted = jellyfin_accounts.Account(
        owner="poly", id="second", username="second", password="second", is_admin=True
    )
    converged = jellyfin_accounts.sync_accounts(
        _server(), (admin_token, promoted), wait=lambda _s: None
    )
    assert converged == (admin_token, promoted)
    assert server.policy_updates == 1
    assert server.users["second"]["IsAdministrator"] is True


def test_the_bootstrap_path_completes_startup(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A server whose wizard is open is completed, then converged."""
    server = _Server()
    server.startup_open = True
    _patched(monkeypatch, server)
    converged = jellyfin_accounts.sync_accounts(
        _server(), (_ACCOUNT,), wait=lambda _s: None
    )
    assert converged == (_ACCOUNT,)
    assert ("POST", "/Startup/Complete", "") in server.calls
    assert server.startup_open is False


def test_a_rejected_sign_in_stops_the_sync(monkeypatch: pytest.MonkeyPatch) -> None:
    """The sign-in failure reaches the caller instead of being swallowed."""
    server = _Server()
    _patched(monkeypatch, server)
    with pytest.raises(
        jellyfin_accounts.JellyfinError,
        match="Jellyfin rejected the credentials for poly",
    ):
        jellyfin_accounts.sync_accounts(_server(), (_ACCOUNT,), wait=lambda _s: None)


def test_a_completed_server_reports_the_sign_in_failure_without_bootstrapping(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A finished wizard cannot create the account, so the password is the fault."""
    server = _Server()
    _patched(monkeypatch, server)
    with pytest.raises(jellyfin_accounts.JellyfinError) as raised:
        jellyfin_accounts.admin_token(
            _server(),
            (jellyfin_accounts.Credentials("owner", "secret"),),
            lambda _s: None,
        )
    assert str(raised.value) == (
        "Jellyfin rejected the credentials for owner and no declared Jellyfin "
        "administrator can reset it, mark one account with isAdmin true in src/users"
    )
    assert not any(path == "/Startup/User" for _, path, _token in server.calls)


def test_a_server_error_during_sign_in_keeps_the_generic_message(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Only a rejected pair blames the password; a server fault does not."""
    server = _Server()
    server.auth_status = 500
    _patched(monkeypatch, server)
    with pytest.raises(jellyfin_accounts.JellyfinError) as raised:
        jellyfin_accounts.admin_token(
            _server(),
            (jellyfin_accounts.Credentials("owner", "secret"),),
            lambda _s: None,
        )
    assert str(raised.value) == (
        "cannot sign in to Jellyfin as owner, the server answered HTTP 500"
    )


def test_an_unanswered_wizard_probe_names_the_address(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A probe that does not answer is a cause apply observed, unlike a timeout."""
    server = _Server()
    server.public_status = 500
    _patched(monkeypatch, server)
    with pytest.raises(jellyfin_accounts.JellyfinError) as raised:
        jellyfin_accounts.admin_token(
            _server(),
            (jellyfin_accounts.Credentials("owner", "secret"),),
            lambda _s: None,
        )
    assert str(raised.value) == (
        "apply could not ask http://127.0.0.1:8096 whether the Jellyfin startup "
        "wizard completed, check that the service is running"
    )
    assert not any(path == "/Startup/User" for _, path, _token in server.calls)


def test_an_unread_permission_is_named_apart_from_a_failed_sign_in(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A ``/Users/Me`` failure is not evidence of a wrong password."""
    server = _Server()
    server.add("owner", "secret", is_admin=False)
    server.me_status = 500
    _patched(monkeypatch, server)
    with pytest.raises(jellyfin_accounts.JellyfinError) as raised:
        jellyfin_accounts.admin_token(
            _server(),
            (jellyfin_accounts.Credentials("owner", "secret"),),
            lambda _s: None,
        )
    assert str(raised.value) == (
        "signed in to Jellyfin as owner but apply could not read its permissions, "
        "the server answered 500 for /Users/Me"
    )


def test_a_permission_reply_without_a_policy_names_that_answer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A 200 that carries no policy is reported as that, not as a missing role."""
    server = _Server()
    server.add("owner", "secret", is_admin=False)
    server.me_policy = False
    _patched(monkeypatch, server)
    with pytest.raises(jellyfin_accounts.JellyfinError) as raised:
        jellyfin_accounts.admin_token(
            _server(),
            (jellyfin_accounts.Credentials("owner", "secret"),),
            lambda _s: None,
        )
    assert str(raised.value) == (
        "signed in to Jellyfin as owner but apply could not read its permissions, "
        "the server answered 200 for /Users/Me without a policy"
    )


def test_an_unreachable_server_is_named_as_unreachable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A status 0 is an unreachable server, never a reply the server gave."""
    server = _Server()
    server.add("owner", "secret", is_admin=False)
    server.me_status = 0
    _patched(monkeypatch, server)
    with pytest.raises(jellyfin_accounts.JellyfinError) as raised:
        jellyfin_accounts.admin_token(
            _server(),
            (jellyfin_accounts.Credentials("owner", "secret"),),
            lambda _s: None,
        )
    assert str(raised.value) == (
        "signed in to Jellyfin as owner but apply could not read its permissions, "
        "the server could not be reached at /Users/Me"
    )


def test_an_open_wizard_that_never_finishes_names_the_account(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A wizard that stays open is the one case that reports a startup timeout."""
    server = _Server()
    server.startup_open = True
    server.startup_user_status = 400
    _patched(monkeypatch, server)
    with pytest.raises(jellyfin_accounts.JellyfinError) as raised:
        jellyfin_accounts.admin_token(
            _server(),
            (jellyfin_accounts.Credentials("owner", "secret"),),
            lambda _s: None,
        )
    assert str(raised.value) == "Jellyfin startup did not complete for owner"
    assert not any(path == "/Startup/Complete" for _, path, _token in server.calls)


def test_a_signed_in_non_admin_is_named(monkeypatch: pytest.MonkeyPatch) -> None:
    """A token without the policy is a different failure from a rejected pair."""
    server = _Server()
    server.add("owner", "secret", is_admin=False)
    _patched(monkeypatch, server)
    with pytest.raises(jellyfin_accounts.JellyfinError) as raised:
        jellyfin_accounts.admin_token(
            _server(),
            (jellyfin_accounts.Credentials("owner", "secret"),),
            lambda _s: None,
        )
    assert str(raised.value) == "owner signed in but is not a Jellyfin administrator"


def test_no_declared_account_names_the_file_to_edit() -> None:
    """A library pass with no declared account points at the declaration."""
    with pytest.raises(jellyfin_accounts.JellyfinError) as raised:
        jellyfin_accounts.admin_token(_server(), (), lambda _s: None)
    assert str(raised.value) == (
        "no Jellyfin account is declared, add one to a user jellyfin.json under "
        "src/users"
    )


def test_a_working_password_is_left_alone(monkeypatch: pytest.MonkeyPatch) -> None:
    """Idempotency: converging twice rewrites nothing the second time."""
    server = _Server()
    server.add("poly", _ACCOUNT.password, is_admin=True)
    _patched(monkeypatch, server)
    assert jellyfin_accounts.sync_accounts(
        _server(), (_ACCOUNT,), wait=lambda _s: None
    ) == (_ACCOUNT,)
    assert not [call for call in server.calls if "Password" in call[1]]


def test_a_stale_password_is_rewritten(monkeypatch: pytest.MonkeyPatch) -> None:
    """Declared credentials that no longer log in are rewritten.

    A second account supplies the admin token, because an account whose password
    is stale cannot log in to fetch one for itself.
    """
    server = _Server()
    server.add("admin", "admin", is_admin=True)
    server.add("poly", "stale", is_admin=True)
    admin = jellyfin_accounts.Account(
        owner="poly", id="admin", username="admin", password="admin", is_admin=True
    )
    _patched(monkeypatch, server)
    assert jellyfin_accounts.sync_accounts(
        _server(), (admin, _ACCOUNT), wait=lambda _s: None
    ) == (admin, _ACCOUNT)
    assert server.passwords["poly"] == _ACCOUNT.password


def test_a_stale_admin_password_converges_through_the_pin_reset(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
) -> None:
    """A stale administrator is reset from the pin file to the SOPS secret."""
    server = _Server()
    root = tmp_path / "Jellyfin"
    admin = _stale_admin(server, root)
    _patched(monkeypatch, server)
    reset = _reset(root, _pin_document(pin=server.pin_value))
    assert jellyfin_accounts.sync_accounts(
        _server(), (admin,), wait=lambda _s: None, reset=reset
    ) == (admin,)
    assert server.passwords["poly"] == "secret"
    assert server.users["poly"]["IsAdministrator"] is True
    paths = [path for _method, path, _token in server.calls]
    assert paths.index("/Users/ForgotPassword") < paths.index(
        "/Users/ForgotPassword/Pin"
    )
    assert paths.index("/Users/ForgotPassword/Pin") < paths.index("/Users/Password")
    forgot = next(
        body for path, body in server.payloads if path == "/Users/ForgotPassword"
    )
    assert forgot == {"EnteredUsername": "poly"}
    changed = next(body for path, body in server.payloads if path == "/Users/Password")
    assert cast("Mapping[str, object]", changed) == {
        "CurrentPw": server.pin_value,
        "NewPw": "secret",
        "ResetPassword": False,
    }


def test_a_stale_non_admin_account_is_forced_to_the_secret_by_the_admin_token(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An administrator token rewrites a stale non-admin without CurrentPw."""
    server = _Server()
    server.add("admin", "admin", is_admin=True)
    server.add("poly", "stale", is_admin=False)
    _patched(monkeypatch, server)
    admin = jellyfin_accounts.Account(
        owner="poly", id="admin", username="admin", password="admin", is_admin=True
    )
    poly = jellyfin_accounts.Account(
        owner="poly", id="primary", username="poly", password="secret"
    )
    assert jellyfin_accounts.sync_accounts(
        _server(), (admin, poly), wait=lambda _s: None
    ) == (admin, poly)
    assert server.passwords["poly"] == "secret"
    assert not any(path == "/Users/ForgotPassword" for _m, path, _t in server.calls)
    password_paths = [
        path
        for _method, path, _token in server.calls
        if path.startswith("/Users/Password")
    ]
    assert len(password_paths) == 1
    assert "userId=" in password_paths[0]
    changed = next(
        body for path, body in server.payloads if path.startswith("/Users/Password")
    )
    assert "CurrentPw" not in cast("Mapping[str, object]", changed)
    assert cast("Mapping[str, object]", changed)["NewPw"] == "secret"


def test_a_pin_file_outside_the_data_root_is_rejected(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
) -> None:
    """A pin path outside the allowed root is never handed to the reader."""
    server = _Server()
    root = tmp_path / "Jellyfin"
    admin = _stale_admin(server, root)
    server.pin_file = tmp_path / "elsewhere" / "passwordreset.POLY.json"
    _patched(monkeypatch, server)
    reset = jellyfin_accounts.PasswordReset(reader=_refuse, roots=(root,))
    with pytest.raises(jellyfin_accounts.JellyfinError) as raised:
        jellyfin_accounts.sync_accounts(
            _server(), (admin,), wait=lambda _s: None, reset=reset
        )
    _assert_clean_error(raised.value, server.pin_value)
    assert "outside the Jellyfin data directory" in str(raised.value)


def test_a_missing_pin_file_is_reported(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
) -> None:
    """A server that wrote no pin file names the user and the missing path."""
    server = _Server()
    root = tmp_path / "Jellyfin"
    admin = _stale_admin(server, root)
    _patched(monkeypatch, server)
    reset = jellyfin_accounts.PasswordReset(reader=_missing, roots=(root,))
    with pytest.raises(jellyfin_accounts.JellyfinError) as raised:
        jellyfin_accounts.sync_accounts(
            _server(), (admin,), wait=lambda _s: None, reset=reset
        )
    _assert_clean_error(raised.value, server.pin_value)
    assert "was not found" in str(raised.value)


def test_an_expired_pin_file_is_reported(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
) -> None:
    """An expired pin never redeems."""
    server = _Server()
    root = tmp_path / "Jellyfin"
    admin = _stale_admin(server, root)
    _patched(monkeypatch, server)
    expired = datetime.now(UTC) - timedelta(minutes=1)
    reset = _reset(root, _pin_document(pin=server.pin_value, expires=expired))
    with pytest.raises(jellyfin_accounts.JellyfinError) as raised:
        jellyfin_accounts.sync_accounts(
            _server(), (admin,), wait=lambda _s: None, reset=reset
        )
    _assert_clean_error(raised.value, server.pin_value)
    assert "expired" in str(raised.value)
    assert not any(path == "/Users/ForgotPassword/Pin" for _m, path, _t in server.calls)


def test_a_pin_file_for_another_user_is_reported(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
) -> None:
    """A pin document naming another account is refused."""
    server = _Server()
    root = tmp_path / "Jellyfin"
    admin = _stale_admin(server, root)
    _patched(monkeypatch, server)
    reset = _reset(root, _pin_document(pin=server.pin_value, username="other"))
    with pytest.raises(jellyfin_accounts.JellyfinError) as raised:
        jellyfin_accounts.sync_accounts(
            _server(), (admin,), wait=lambda _s: None, reset=reset
        )
    _assert_clean_error(raised.value, server.pin_value)
    assert "names other" in str(raised.value)
    assert not any(path == "/Users/ForgotPassword/Pin" for _m, path, _t in server.calls)


def test_a_rejected_pin_redeem_is_reported(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
) -> None:
    """A refused pin redeem names the user and the server status."""
    server = _Server()
    root = tmp_path / "Jellyfin"
    admin = _stale_admin(server, root)
    server.redeem_status = 404
    _patched(monkeypatch, server)
    reset = _reset(root, _pin_document(pin=server.pin_value))
    with pytest.raises(jellyfin_accounts.JellyfinError) as raised:
        jellyfin_accounts.sync_accounts(
            _server(), (admin,), wait=lambda _s: None, reset=reset
        )
    _assert_clean_error(raised.value, server.pin_value)
    assert "rejected the pin with HTTP 404" in str(raised.value)


def test_a_failed_password_overwrite_after_the_reset_is_reported(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
) -> None:
    """A refused password write names the user and the server status."""
    server = _Server()
    root = tmp_path / "Jellyfin"
    admin = _stale_admin(server, root)
    server.password_status = 403
    _patched(monkeypatch, server)
    reset = _reset(root, _pin_document(pin=server.pin_value))
    with pytest.raises(jellyfin_accounts.JellyfinError) as raised:
        jellyfin_accounts.sync_accounts(
            _server(), (admin,), wait=lambda _s: None, reset=reset
        )
    _assert_clean_error(raised.value, server.pin_value)
    assert "setting the password failed with HTTP 403" in str(raised.value)


def test_a_reader_permission_error_names_the_host_path(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
) -> None:
    """An unreadable data directory names the path and the host reader."""
    server = _Server()
    root = tmp_path / "Jellyfin"
    admin = _stale_admin(server, root)
    _patched(monkeypatch, server)
    reset = jellyfin_accounts.PasswordReset(reader=_denied, roots=(root,))
    with pytest.raises(jellyfin_accounts.JellyfinError) as raised:
        jellyfin_accounts.sync_accounts(
            _server(), (admin,), wait=lambda _s: None, reset=reset
        )
    _assert_clean_error(raised.value, server.pin_value)
    assert str(server.pin_file) in str(raised.value)
    assert "host reader could not read the Jellyfin data directory" in str(raised.value)


def test_no_declared_administrator_stops_before_a_reset(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
) -> None:
    """A rejected non-admin with no declared administrator never requests a pin."""
    server = _Server()
    server.add("poly", "stale", is_admin=False)
    _patched(monkeypatch, server)
    reset = _reset(tmp_path, _pin_document())
    with pytest.raises(jellyfin_accounts.JellyfinError) as raised:
        jellyfin_accounts.admin_token(
            _server(), (_ACCOUNT,), lambda _s: None, reset=reset
        )
    _assert_clean_error(raised.value, "A1-B2-C3-D4")
    assert "no declared Jellyfin administrator" in str(raised.value)
    assert not any(path == "/Users/ForgotPassword" for _m, path, _t in server.calls)


def test_a_failing_user_list_stops_the_convergence(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """There is nothing to converge against, and it is an error, not a skip."""
    server = _Server()
    server.add("poly", _ACCOUNT.password, is_admin=True)
    server.listed = 500
    _patched(monkeypatch, server)
    with pytest.raises(jellyfin_accounts.JellyfinError, match="failed to list"):
        jellyfin_accounts.sync_accounts(_server(), (_ACCOUNT,), wait=lambda _s: None)


def _repo(tmp_path: pathlib.Path, secrets: dict[str, object]) -> pathlib.Path:
    """Return a repository root whose one user has a secret file."""
    directory = tmp_path / "src" / "secrets" / "users"
    directory.mkdir(parents=True)
    (directory / "poly.yml").write_text("secrets: {}\n")
    return tmp_path


def test_accounts_resolve_their_secret_keys(tmp_path: pathlib.Path) -> None:
    """The declaration names keys; the values come from the decrypted file."""
    repo = _repo(tmp_path, {})
    record: dict[str, object] = {
        "name": "poly",
        "jellyfin": {
            "accounts": [
                {
                    "id": "primary",
                    "usernameSecretKey": "jellyfinUsername",
                    "passwordSecretKey": "jellyfinPassword",
                    "isAdmin": True,
                }
            ]
        },
    }
    resolved = jellyfin_accounts.accounts(
        (cast("Mapping[str, JSON]", record),),
        repo,
        decrypt=lambda _path: {"jellyfinUsername": "poly", "jellyfinPassword": "pw"},
    )
    assert resolved == (
        jellyfin_accounts.Account(
            owner="poly",
            id="primary",
            username="poly",
            password="pw",
            is_admin=True,
        ),
    )


def test_a_missing_secret_file_skips_the_user(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Account declarations for a user with no secret file are reported, not guessed."""
    reported: list[str] = []
    monkeypatch.setattr(
        jellyfin_accounts, "report", lambda _c, _l, message: reported.append(message)
    )
    record: dict[str, object] = {
        "name": "poly",
        "jellyfin": {"accounts": [{"id": "primary"}]},
    }
    repo = tmp_path
    (repo / "src" / "secrets" / "users").mkdir(parents=True)
    assert (
        jellyfin_accounts.accounts(
            (cast("Mapping[str, JSON]", record),), repo, decrypt=lambda _p: {}
        )
        == ()
    )
    assert reported == [
        "users/poly.yml not found, skipping account declarations for this user"
    ]


def test_a_declaration_missing_its_keys_is_reported(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Half a credential pair cannot be resolved, so it is skipped."""
    reported: list[str] = []
    monkeypatch.setattr(
        jellyfin_accounts, "report", lambda _c, _l, message: reported.append(message)
    )
    record: dict[str, object] = {
        "name": "poly",
        "jellyfin": {
            "accounts": [{"id": "primary", "usernameSecretKey": "onlyUsername"}]
        },
    }
    assert (
        jellyfin_accounts.accounts(
            (cast("Mapping[str, JSON]", record),),
            _repo(tmp_path, {}),
            decrypt=lambda _p: {"onlyUsername": "x"},
        )
        == ()
    )
    assert "missing usernameSecretKey and passwordSecretKey" in reported[0]
