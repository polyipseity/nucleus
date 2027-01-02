"""Converge Jellyfin accounts declared in the user registry.

Each account names two secret keys, so no plaintext credential lives in
``users.json``. The server is converged over its HTTP API, and every step is
idempotent: an existing account is never recreated, a password is only rewritten
when the declared one no longer logs in, and a declared administrator recovers
through the server's local PIN reset flow so the SOPS secret is the password.
"""

import json
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import cast

from nucleus.core import jsonio, output
from nucleus.core.jsonio import JSON
from nucleus.core.output import Level
from nucleus_apply import stages

"""Public API of this module."""
__all__ = (
    "Account",
    "Credentials",
    "JellyfinError",
    "PasswordReset",
    "Reply",
    "Server",
    "admin_token",
    "as_object",
    "authenticate",
    "call",
    "is_admin",
    "pin_mapping",
    "ready",
    "report",
    "sync_accounts",
    "within",
)

"""The Jellyfin identity display name every line reports under."""
_COMMAND = stages.JELLYFIN.name

"""The default client identity unless a caller names another."""
_AUTHORIZATION = (
    'MediaBrowser Client="nucleus apply", DeviceId="windows-apply", '
    'Device="Windows", Version="1.0.0"'
)

"""How long to wait for the server before skipping, in seconds."""
_READY_SECONDS = 60

"""How long to wait for the bootstrap admin to appear, in seconds."""
_BOOTSTRAP_SECONDS = 15

"""The request timeout, in seconds."""
_TIMEOUT = 10

"""The failure a registry with no declared account produces."""
_NO_ACCOUNT = (
    "no Jellyfin account is declared, add one to a user jellyfin.json under src/users"
)

"""The JSON fields a Jellyfin password reset pin file carries."""
_PIN_FIELDS = frozenset({"ExpirationDate", "Pin", "PinFile", "UserName"})


class JellyfinError(RuntimeError):
    """The server cannot be converged, and a human has to act."""


@dataclass(frozen=True, slots=True)
class Credentials:
    """A resolved login pair, with the declared administrator flag attached."""

    username: str
    """The Jellyfin user name."""

    password: str
    """The Jellyfin password."""

    is_admin: bool = False
    """Whether the declaration marks the account as an administrator."""


@dataclass(frozen=True, slots=True)
class PasswordReset:
    """The host-local PIN reader and the data roots it may read from."""

    reader: Callable[[Path], Mapping[str, JSON]]
    """Read one server PIN file as its parsed JSON object."""

    roots: tuple[Path, ...]
    """The Jellyfin data roots a PIN file path must resolve inside."""


@dataclass(frozen=True, slots=True)
class Server:
    """A reachable Jellyfin server."""

    base_url: str
    """The API root, without a trailing slash."""

    authorization: str = _AUTHORIZATION
    """The client identity Jellyfin expects on every request."""

    ready_timeout: int = _READY_SECONDS
    """How long to wait for ``/System/Info/Public`` to answer."""

    poll: Callable[[float], None] = time.sleep
    """The wait, so tests need no wall clock."""


@dataclass(frozen=True, slots=True)
class Account:
    """One declared account, with its credentials already resolved."""

    owner: str
    """The registry user that declared it."""

    id: str
    """The declaration's own id, used in messages only."""

    username: str
    """The Jellyfin user name."""

    password: str
    """The Jellyfin password."""

    is_admin: bool = False
    """Whether the account carries the administrator policy."""


@dataclass(frozen=True, slots=True)
class Reply:
    """One API answer."""

    status: int
    body: JSON = None


@dataclass(frozen=True, slots=True)
class _Policy:
    """What one account's policy read said, with the status the server gave it."""

    is_admin: bool | None
    """Whether the account is an administrator, or ``None`` when unread."""

    status: int
    """The status ``/Users/Me`` answered."""


def within(path: Path, roots: Sequence[Path]) -> bool:
    """Return whether ``path`` resolves inside one of ``roots``."""
    resolved = path.resolve()
    return any(resolved.is_relative_to(root.resolve()) for root in roots)


def pin_mapping(text: str, path: Path) -> Mapping[str, JSON]:
    """Return the JSON object ``text`` holds, rejecting every other shape."""
    parsed = jsonio.loads(text, source=str(path))
    if not isinstance(parsed, dict):
        raise TypeError(f"{path} does not hold a JSON object")
    # WHY the cast: narrowing a ``Mapping`` drops its key and value arguments.
    return cast("Mapping[str, JSON]", parsed)


def sync_accounts(
    server: Server,
    accounts: Sequence[Account],
    *,
    wait: Callable[[float], None] = time.sleep,
    reset: PasswordReset | None = None,
) -> tuple[Account, ...]:
    """Converge every declared account, returning the ones that converged.

    The server is given ``server.ready_timeout`` seconds to answer before the
    whole step is skipped, because a host that never enabled Jellyfin must not
    fail an apply.
    """
    if not accounts:
        return ()
    if not ready(server, wait):
        _say(
            Level.WARNING,
            f"API at {server.base_url} is not reachable, skipping account convergence",
        )
        return ()
    token = admin_token(server, accounts, wait, reset=reset)
    converged: list[Account] = []
    for account in accounts:
        if _converge(server, account, token, wait):
            converged.append(account)
    return tuple(converged)


def ready(server: Server, wait: Callable[[float], None]) -> bool:
    """Return whether the public info endpoint answers within the budget."""
    for _second in range(max(server.ready_timeout, 0)):
        if call(server, "GET", "/System/Info/Public").status == 200:
            return True
        wait(1)
    return False


def _say(level: Level | None, message: str) -> None:
    """Report one line under this module's command name."""
    report(_COMMAND, level, message)


def _wizard_complete(server: Server) -> bool:
    """Return whether the server startup wizard is already finished.

    Raises:
        JellyfinError: When the probe does not answer, because a server that
            could not be asked is not evidence that the wizard is open.
    """
    reply = call(server, "GET", "/System/Info/Public")
    if reply.status != 200:
        raise JellyfinError(
            f"apply could not ask {server.base_url} whether the Jellyfin startup "
            "wizard completed, check that the service is running"
        )
    return as_object(reply.body).get("StartupWizardCompleted") is True


def admin_token(
    server: Server,
    accounts: Sequence[Account | Credentials],
    wait: Callable[[float], None],
    *,
    reset: PasswordReset | None = None,
) -> str:
    """Return an administrator token, resetting or bootstrapping when needed.

    Declared credentials are tried first, so a working pair needs no reset. When
    no administrator token is found and the startup wizard is complete, every
    declared administrator is reset through the local PIN flow. An open wizard
    is the first apply, where the bootstrap creates the account. An account that
    does sign in but whose permissions cannot be read is reported as that, since
    the password is not the fault there.
    """
    if not accounts:
        raise JellyfinError(_NO_ACCOUNT)
    signed_in: list[Account | Credentials] = []
    unread: list[tuple[Account | Credentials, int]] = []
    rejected: list[tuple[Account | Credentials, int]] = []
    for account in accounts:
        token, status = _sign_in(
            server, Credentials(account.username, account.password)
        )
        if not token:
            rejected.append((account, status))
            continue
        policy = _admin_state(server, token)
        if policy.is_admin is True:
            return token
        if policy.is_admin is False:
            signed_in.append(account)
        else:
            unread.append((account, policy.status))
    bootstrap = Credentials(accounts[0].username, accounts[0].password)
    if _wizard_complete(server):
        administrators = [account for account in accounts if account.is_admin]
        if administrators:
            return _reset_admin_password_for(server, administrators, wait, reset=reset)
        if signed_in:
            raise JellyfinError(
                f"{signed_in[0].username} signed in but is not a Jellyfin administrator"
            )
        if unread:
            account, status = unread[0]
            raise JellyfinError(_unread_message(account, status))
        raise JellyfinError(_sign_in_message(accounts, rejected))
    if signed_in:
        raise JellyfinError(
            f"{signed_in[0].username} signed in but is not a Jellyfin administrator"
        )
    if unread:
        account, status = unread[0]
        raise JellyfinError(_unread_message(account, status))
    started = call(
        server,
        "POST",
        "/Startup/User",
        body={"Name": bootstrap.username, "Password": bootstrap.password},
    )
    if started.status == 204:
        # WHY the reply is discarded: completing the wizard has no value to read,
        # and a failure here shows up as the retry below finding no token.
        call(server, "POST", "/Startup/Complete")
    for _attempt in range(_BOOTSTRAP_SECONDS):
        token = authenticate(server, bootstrap)
        if token and is_admin(server, token):
            return token
        wait(1)
    raise JellyfinError(f"Jellyfin startup did not complete for {bootstrap.username}")


def _reset_admin_password_for(
    server: Server,
    administrators: Sequence[Account | Credentials],
    wait: Callable[[float], None],
    *,
    reset: PasswordReset | None,
) -> str:
    """Reset the first declared administrator that the local PIN flow recovers."""
    errors: list[JellyfinError] = []
    for account in administrators:
        try:
            return _reset_admin_password(server, account, wait, reset)
        except JellyfinError as error:
            errors.append(error)
    raise errors[0]


def _reset_admin_password(
    server: Server,
    account: Account | Credentials,
    wait: Callable[[float], None],
    reset: PasswordReset | None,
) -> str:
    """Force ``account`` to its SOPS secret through the local PIN reset flow.

    Raises:
        JellyfinError: When any step fails, naming the account and cause only.
    """
    del wait  # WHY: Jellyfin finishes every reset step before it answers.
    username = account.username
    secret = account.password
    if reset is None:
        raise JellyfinError(
            f"cannot reset the Jellyfin password for {username}, no host reader is "
            "configured for the Jellyfin data directory"
        )
    requested = call(
        server,
        "POST",
        "/Users/ForgotPassword",
        body={"EnteredUsername": username},
    )
    if requested.status != 200:
        raise JellyfinError(
            f"cannot reset the Jellyfin password for {username}, "
            f"POST /Users/ForgotPassword answered HTTP {requested.status}"
        )
    pin_path = _reply_text(requested.body, "PinFile")
    if not pin_path:
        raise JellyfinError(
            f"cannot reset the Jellyfin password for {username}, the forgot "
            "password reply named no pin file"
        )
    pin_file = Path(pin_path)
    if not within(pin_file, reset.roots):
        raise JellyfinError(
            f"cannot reset the Jellyfin password for {username}, the pin file "
            f"{pin_file} is outside the Jellyfin data directory"
        )
    try:
        document = reset.reader(pin_file)
        pin = _pin_document(document)
    except PermissionError:
        raise JellyfinError(
            f"cannot reset the Jellyfin password for {username}, the host reader "
            f"could not read the Jellyfin data directory at {pin_file}"
        ) from None
    except FileNotFoundError:
        raise JellyfinError(
            f"cannot reset the Jellyfin password for {username}, the pin file "
            f"{pin_file} was not found"
        ) from None
    except OSError as error:
        raise JellyfinError(
            f"cannot reset the Jellyfin password for {username}, the host reader "
            f"could not read the pin file {pin_file}: {error}"
        ) from None
    except (TypeError, ValueError) as error:
        raise JellyfinError(
            f"cannot reset the Jellyfin password for {username}, {error}"
        ) from None
    if pin.username != username:
        raise JellyfinError(
            f"cannot reset the Jellyfin password for {username}, the pin file "
            f"names {pin.username}"
        )
    if pin.expiration <= datetime.now(UTC):
        raise JellyfinError(
            f"cannot reset the Jellyfin password for {username}, the pin expired"
        )
    redeemed = call(server, "POST", "/Users/ForgotPassword/Pin", body={"Pin": pin.pin})
    if redeemed.status != 200 or not _pin_redeemed(redeemed.body):
        raise JellyfinError(
            f"cannot reset the Jellyfin password for {username}, the server "
            f"rejected the pin with HTTP {redeemed.status}"
        )
    token, status = _sign_in(server, Credentials(username, pin.pin))
    if not token:
        raise JellyfinError(
            f"cannot reset the Jellyfin password for {username}, signing in with "
            f"the pin failed with HTTP {status}"
        )
    changed = call(
        server,
        "POST",
        "/Users/Password",
        token=token,
        body={"CurrentPw": pin.pin, "NewPw": secret, "ResetPassword": False},
    )
    if changed.status != 204:
        raise JellyfinError(
            f"cannot reset the Jellyfin password for {username}, setting the "
            f"password failed with HTTP {changed.status}"
        )
    renewed, renewed_status = _sign_in(server, Credentials(username, secret))
    if not renewed:
        raise JellyfinError(
            f"cannot reset the Jellyfin password for {username}, signing in with "
            f"the new password failed with HTTP {renewed_status}"
        )
    if not is_admin(server, renewed):
        raise JellyfinError(f"{username} signed in but is not a Jellyfin administrator")
    return renewed


def _converge(
    server: Server, account: Account, token: str, wait: Callable[[float], None]
) -> bool:
    """Create or update one account, returning whether it converged."""
    listed = call(server, "GET", "/Users", token=token)
    if listed.status != 200:
        _say(Level.WARNING, "failed to list users, stopping account convergence")
        raise JellyfinError("failed to list Jellyfin users")
    existing = _find(listed.body, account.username)
    if existing is None:
        created = call(
            server,
            "POST",
            "/Users/New",
            token=token,
            body={"Name": account.username, "Password": account.password},
        )
        if created.status != 200:
            _say(
                Level.WARNING,
                f"failed to create account '{account.username}', HTTP {created.status}",
            )
            return False
        _say(None, f"created account '{account.username}'.")
        existing = created.body
    identifier = _identifier(existing)
    if not identifier:
        _say(
            Level.WARNING,
            f"created account '{account.username}' but failed to resolve user id "
            "for policy convergence.",
        )
        return False
    detail = call(server, "GET", f"/Users/{identifier}", token=token)
    if detail.status != 200 or not isinstance(detail.body, dict):
        _say(
            Level.WARNING,
            f"failed to query account details for '{account.username}', "
            f"HTTP {detail.status}",
        )
        return False
    policy = as_object(detail.body).get("Policy")
    if not isinstance(policy, dict):
        _say(
            Level.WARNING,
            f"missing policy payload for '{account.username}', skipping admin "
            "policy convergence",
        )
        return False
    current = as_object(policy).get("IsAdministrator") is True
    if current != account.is_admin:
        body = dict(as_object(policy))
        body["IsAdministrator"] = account.is_admin
        updated = call(
            server, "POST", f"/Users/{identifier}/Policy", token=token, body=body
        )
        if updated.status == 204:
            _say(
                None,
                f"updated admin policy for account '{account.username}' to "
                f"{account.is_admin}.",
            )
        else:
            _say(
                Level.WARNING,
                f"failed to update admin policy for '{account.username}', "
                f"HTTP {updated.status}",
            )
    # WHY authenticate before rewriting the password: the declared credentials
    # working is the only evidence that nothing needs changing, and rewriting a
    # working password would invalidate every client session for no gain.
    if authenticate(server, Credentials(account.username, account.password)):
        return True
    rewritten = call(
        server,
        "POST",
        f"/Users/Password?userId={identifier}",
        token=token,
        body={"ResetPassword": False, "NewPw": account.password},
    )
    if rewritten.status == 204:
        _say(None, f"updated password for account '{account.username}'.")
        return True
    _say(
        Level.WARNING,
        f"failed to update password for '{account.username}', HTTP {rewritten.status}",
    )
    return False


def authenticate(server: Server, account: Credentials) -> str:
    """Return an access token for ``account``, or an empty string."""
    return _sign_in(server, account)[0]


def _sign_in(server: Server, account: Credentials) -> tuple[str, int]:
    """Return the access token the server issued, or an empty token, and its status."""
    reply = call(
        server,
        "POST",
        "/Users/AuthenticateByName",
        body={"Username": account.username, "Pw": account.password},
    )
    if reply.status != 200 or not isinstance(reply.body, dict):
        return "", reply.status
    token = as_object(reply.body).get("AccessToken")
    return (token if isinstance(token, str) else ""), reply.status


def _sign_in_message(
    accounts: Sequence[Account | Credentials],
    rejected: Sequence[tuple[Account | Credentials, int]],
) -> str:
    """Return the message for declared credentials the server did not accept.

    WHY 401 alone: a rejected pair is the operator's to fix, while any other
    status says nothing about the declared credentials.
    """
    for account, status in rejected:
        if status != 401:
            return _status_message(account, status)
    names = ", ".join(account.username for account in accounts)
    return (
        f"Jellyfin rejected the credentials for {names} and no declared Jellyfin "
        "administrator can reset it, mark one account with isAdmin true in src/users"
    )


def _status_message(account: Account | Credentials, status: int) -> str:
    """Return the message for a sign-in the server answered with ``status``."""
    if status == 0:
        return (
            f"cannot sign in to Jellyfin as {account.username}, the server could "
            "not be reached"
        )
    return (
        f"cannot sign in to Jellyfin as {account.username}, the server answered "
        f"HTTP {status}"
    )


def is_admin(server: Server, token: str) -> bool:
    """Return whether the token belongs to an administrator."""
    return _admin_state(server, token).is_admin is True


def _admin_state(server: Server, token: str) -> _Policy:
    """Return the administrator policy and the status the server answered with it."""
    reply = call(server, "GET", "/Users/Me", token=token)
    if reply.status != 200 or not isinstance(reply.body, dict):
        return _Policy(None, reply.status)
    policy = as_object(reply.body).get("Policy")
    if not isinstance(policy, dict):
        return _Policy(None, reply.status)
    return _Policy(as_object(policy).get("IsAdministrator") is True, reply.status)


def _unread_message(account: Account | Credentials, status: int) -> str:
    """Return the message for a sign-in whose administrator policy was unreadable."""
    if status == 0:
        return (
            f"signed in to Jellyfin as {account.username} but apply could not read its "
            "permissions, the server could not be reached at /Users/Me"
        )
    if status == 200:
        return (
            f"signed in to Jellyfin as {account.username} but apply could not read its "
            "permissions, the server answered 200 for /Users/Me without a policy"
        )
    return (
        f"signed in to Jellyfin as {account.username} but apply could not read its "
        f"permissions, the server answered {status} for /Users/Me"
    )


@dataclass(frozen=True, slots=True)
class _Pin:
    """One validated Jellyfin password reset pin document."""

    pin: str
    """The reset pin the server wrote."""

    username: str
    """The user the pin resets."""

    expiration: datetime
    """When the pin stops being redeemable."""


def _pin_document(document: Mapping[str, JSON]) -> _Pin:
    """Return the validated pin document, rejecting missing or unknown fields."""
    unknown = set(document) - _PIN_FIELDS
    if unknown:
        raise ValueError("the pin file holds an unknown field")
    if "PinFile" in document and not isinstance(document["PinFile"], str):
        raise ValueError("the pin file holds an invalid PinFile")
    pin = _pin_text(document, "Pin")
    username = _pin_text(document, "UserName")
    expiration = _pin_text(document, "ExpirationDate")
    try:
        parsed = datetime.fromisoformat(expiration)
    except ValueError:
        raise ValueError("the pin file holds an invalid ExpirationDate") from None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return _Pin(pin=pin, username=username, expiration=parsed)


def _pin_text(document: Mapping[str, JSON], key: str) -> str:
    """Return the non-empty text field ``key`` of a pin document."""
    if key not in document:
        raise ValueError(f"the pin file is missing {key}")
    value = document[key]
    if not isinstance(value, str) or not value:
        raise ValueError(f"the pin file holds an invalid {key}")
    return value


def _reply_text(body: JSON, key: str) -> str:
    """Return the text field ``key`` of an API reply, or an empty string."""
    if not isinstance(body, dict):
        return ""
    values = as_object(body)
    if key not in values:
        return ""
    value = values[key]
    return value if isinstance(value, str) else ""


def _pin_redeemed(body: JSON) -> bool:
    """Return whether the redeem reply reports the pin was accepted."""
    if not isinstance(body, dict):
        return False
    values = as_object(body)
    return "Success" in values and values["Success"] is True


def _find(body: JSON, username: str) -> Mapping[str, JSON] | None:
    """Return the listed user named ``username``, if the server lists one."""
    if not isinstance(body, list):
        return None
    for item in cast("Sequence[JSON]", body):
        if isinstance(item, dict) and as_object(item).get("Name") == username:
            return as_object(item)
    return None


def _identifier(body: JSON) -> str:
    """Return the ``Id`` of a user object, or an empty string."""
    if not isinstance(body, dict):
        return ""
    identifier = as_object(body).get("Id")
    return identifier if isinstance(identifier, str) else ""


def as_object(value: JSON) -> Mapping[str, JSON]:
    """Return ``value`` as an object, or an empty one when it is not."""
    if not isinstance(value, dict):
        return dict[str, JSON]()
    # WHY: narrowing a ``Mapping`` drops its key and value arguments, which
    # ``JSON`` itself declares.
    return cast("Mapping[str, JSON]", value)


def call(
    server: Server,
    method: str,
    path: str,
    *,
    token: str = "",
    body: Mapping[str, JSON] | None = None,
) -> Reply:
    """Make one API call, reporting an unreachable server as status 0."""
    request = urllib.request.Request(f"{server.base_url}{path}", method=method)
    request.add_header(
        "Authorization",
        f"{server.authorization}, Token={token}" if token else server.authorization,
    )
    payload: bytes | None = None
    if body is not None:
        request.add_header("Content-Type", "application/json")
        payload = json.dumps(body).encode()
    try:
        with urllib.request.urlopen(
            request, data=payload, timeout=_TIMEOUT
        ) as response:
            return Reply(status=response.status, body=_decode(response.read()))
    except urllib.error.HTTPError as error:
        return Reply(status=error.code, body=_decode(error.read()))
    except urllib.error.URLError:
        return Reply(status=0)


def _decode(raw: bytes) -> JSON:
    """Return the decoded body, or ``None`` when it is not JSON."""
    if not raw:
        return None
    try:
        return jsonio.loads(raw.decode())
    except UnicodeDecodeError, ValueError:
        return None


def accounts(
    records: Iterable[Mapping[str, JSON]],
    repo_root: Path,
    *,
    decrypt: Callable[[Path], Mapping[str, JSON]],
) -> tuple[Account, ...]:
    """Resolve every declared account from the registry records.

    ``decrypt`` turns a user's secret file into its plaintext mapping, so the
    identity chain belongs to the caller and not to this module.
    """
    resolved: list[Account] = []
    for record in records:
        name = record.get("name")
        if not isinstance(name, str):
            continue
        declared = _declared(record)
        if not declared:
            continue
        secret_file = repo_root / "src" / "secrets" / "users" / f"{name}.yml"
        if not secret_file.is_file():
            _say(
                Level.WARNING,
                f"users/{name}.yml not found, skipping account declarations for "
                "this user",
            )
            continue
        try:
            secrets = decrypt(secret_file)
        except OSError as error:
            _say(
                Level.WARNING,
                f"failed to decrypt {secret_file}, skipping account declarations "
                f"for {name}: {error}",
            )
            continue
        resolved.extend(_account(name, declared, secrets))
    return tuple(resolved)


def _declared(record: Mapping[str, JSON]) -> Sequence[Mapping[str, JSON]]:
    """Return the account declarations one registry record carries."""
    jellyfin = record.get("jellyfin")
    if not isinstance(jellyfin, dict):
        return ()
    declared = as_object(jellyfin).get("accounts")
    if not isinstance(declared, list):
        return ()
    return tuple(
        as_object(item)
        for item in cast("Sequence[JSON]", declared)
        if isinstance(item, dict)
    )


def _account(
    owner: str, declared: Sequence[Mapping[str, JSON]], secrets: Mapping[str, JSON]
) -> tuple[Account, ...]:
    """Resolve the declared accounts against one user's secret file."""
    resolved: list[Account] = []
    for declaration in declared:
        account_id = declaration.get("id")
        label = account_id if isinstance(account_id, str) else "<unnamed>"
        username_key = declaration.get("usernameSecretKey")
        password_key = declaration.get("passwordSecretKey")
        if not isinstance(username_key, str) or not isinstance(password_key, str):
            _say(
                Level.WARNING,
                f"account '{label}' for user '{owner}' is missing "
                "usernameSecretKey and passwordSecretKey, skipping",
            )
            continue
        username = secrets.get(username_key)
        password = secrets.get(password_key)
        if not isinstance(username, str) or not isinstance(password, str):
            _say(
                Level.WARNING,
                f"account '{label}' for user '{owner}' has missing secret values, "
                "skipping",
            )
            continue
        resolved.append(
            Account(
                owner=owner,
                id=label,
                username=username,
                password=password,
                is_admin=declaration.get("isAdmin") is True,
            )
        )
    return tuple(resolved)


def report(command: str, level: Level | None, message: str) -> None:
    """Write one console line for ``message`` at ``level``."""
    output.emit(
        command,
        message,
        level=level,
        palette=output.palette(),
        stdout=sys.stdout,
        stderr=sys.stderr,
    )
