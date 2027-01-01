"""Converge the shared Jellyfin instance from the user registry.

Every user's merged ``jellyfin`` block declares accounts and library folders, the
credentials come from that user's SOPS secret file, and the server is converged
over its HTTP API. Accounts run before libraries, because the library pass
authenticates as a declared account.

The convergence itself, the API client, and the library option comparison live in
:mod:`nucleus_apply.jellyfin_accounts` and :mod:`nucleus_apply.jellyfin_libraries`,
so the hosts share one implementation and this module only supplies what differs:
the POSIX host name, the POSIX identity chain that decrypts a secret file, and
the client identity the server records.
"""

import shutil
import time
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import cast

from nucleus.core import jsonio, sops, stream, users
from nucleus.core.jsonio import JSON
from nucleus.core.progress import Progress
from nucleus_apply import console, env, jellyfin_accounts, jellyfin_libraries

"""Public API of this module."""
__all__ = ("sync",)

"""The label every line this command writes carries."""
_COMMAND = "jellyfin"

"""The client identity Jellyfin records for this host."""
_AUTHORIZATION = (
    'MediaBrowser Client="nucleus apply", DeviceId="posix-apply", '
    'Device="POSIX", Version="1.0.0"'
)

"""The assembled registry's last key, which names a user instead of holding one."""
_PRIMARY_USER = "primaryUser"


def sync(
    root: Path,
    *,
    wait: Callable[[float], None] = time.sleep,
    report: stream.Report | None = None,
    stage: str = "post-apply",
    progress: Progress | None = None,
) -> None:
    """Converge the accounts and libraries ``root``'s registry declares.

    A checkout without ``src/users`` declares nothing and is a no-op. A server
    that cannot be reached is skipped with a warning, because a host that never
    enabled Jellyfin must not fail an apply.

    Raises:
        ApplyError: When the registry cannot be read, no declared account can
            administer the server, or the service registry declares no API root.
    """
    if not (root / "src" / "users").is_dir():
        return
    sops = shutil.which("sops")
    if sops is None:
        console.say("sops is not available, skipping sync", label=_COMMAND)
        return
    records = _records(_registry(root))
    decrypt = _decryption(root, sops, report=report, stage=stage, progress=progress)
    server = jellyfin_accounts.Server(
        base_url=_base_url(root), authorization=_AUTHORIZATION
    )
    try:
        accounts = jellyfin_accounts.accounts(records, root, decrypt=decrypt)
        jellyfin_accounts.sync_accounts(server, accounts, wait=wait)
        declared, credentials = jellyfin_libraries.libraries(
            records, root, decrypt=decrypt
        )
        jellyfin_libraries.provision_libraries(server, declared, credentials, wait=wait)
    except jellyfin_accounts.JellyfinError as error:
        console.error(str(error), label=_COMMAND)


def _registry(root: Path) -> Mapping[str, JSON]:
    """Return ``root``'s user registry, assembled for this host."""
    try:
        return users.assemble(root, env.host_name())
    except (users.RegistryError, OSError, ValueError) as error:
        console.error(f"failed to read the user registry: {error}", label=_COMMAND)


def _records(registry: Mapping[str, JSON]) -> tuple[Mapping[str, JSON], ...]:
    """Return one record per user, carrying the name the Jellyfin passes read."""
    records: list[Mapping[str, JSON]] = []
    for name, entry in registry.items():
        if name == _PRIMARY_USER:
            continue
        # WHY the cast: the assembly projects every user through one fixed
        # object shape, so the alias's loss of its type arguments is all that
        # stands between each entry and a record.
        records.append({"name": name, **cast("Mapping[str, JSON]", entry)})
    return tuple(records)


def _base_url(root: Path) -> str:
    """Return the API root the service registry declares for Jellyfin."""
    document = env.services_document(root)
    jellyfin = _object(document.get("jellyfin"))
    network = _object(jellyfin.get("network")) if jellyfin is not None else None
    http = _object(network.get("http")) if network is not None else None
    host = http.get("host") if http is not None else None
    port = http.get("port") if http is not None else None
    if not isinstance(host, str) or not isinstance(port, int) or isinstance(port, bool):
        console.error(
            "services.json declares no jellyfin network.http host and port",
            label=_COMMAND,
        )
    return f"http://{host}:{port}"


def _decryption(
    root: Path,
    sops: str,
    *,
    report: stream.Report | None = None,
    stage: str = "post-apply",
    progress: Progress | None = None,
) -> Callable[[Path], Mapping[str, JSON]]:
    """Return the decryptor both passes share, reading each secret file once."""
    cached: dict[Path, Mapping[str, JSON]] = {}

    def decrypt(secret_file: Path) -> Mapping[str, JSON]:
        """Return ``secret_file``'s plaintext, decrypting it at most once."""
        if secret_file not in cached:
            cached[secret_file] = _secret(
                root, secret_file, sops, report=report, stage=stage, progress=progress
            )
        return cached[secret_file]

    return decrypt


def _secret(
    root: Path,
    secret_file: Path,
    sops_exe: str,
    *,
    report: stream.Report | None = None,
    stage: str = "post-apply",
    progress: Progress | None = None,
) -> Mapping[str, JSON]:
    """Return the plaintext secret document the shared decryptor produces.

    Raises:
        OSError: When the identity chain cannot decrypt the file, which is the
            failure the Jellyfin passes report and skip a user for.
    """
    try:
        plaintext = sops.decrypt(
            secret_file=secret_file,
            repo_root=root,
            sops=sops_exe,
            report=report,
            stage=stage,
            progress=progress,
        )
    except sops.SopsError as cause:
        raise OSError(str(cause)) from cause
    document = _object(jsonio.loads(plaintext, source=str(secret_file)))
    if document is None:
        raise OSError(f"{secret_file} does not hold a JSON object")
    return document


def _object(value: JSON) -> Mapping[str, JSON] | None:
    """Return ``value`` as a string-keyed object, or ``None`` when it is not one."""
    if not isinstance(value, Mapping):
        return None
    # WHY the cast: the recursive `JSON` alias loses its type arguments.
    return cast("Mapping[str, JSON]", value)
