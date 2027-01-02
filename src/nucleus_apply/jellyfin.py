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
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import cast

from nucleus.core import jsonio, sops, stream, users
from nucleus.core.jsonio import JSON
from nucleus.core.progress import Progress
from nucleus_apply import console, env, jellyfin_accounts, jellyfin_libraries, stages

"""Public API of this module."""
__all__ = ("data_root", "password_reset", "pin_reader", "sync")

"""The client identity Jellyfin records for this host."""
_AUTHORIZATION = (
    'MediaBrowser Client="nucleus apply", DeviceId="posix-apply", '
    'Device="POSIX", Version="1.0.0"'
)

"""The assembled registry's last key, which names a user instead of holding one."""
_PRIMARY_USER = "primaryUser"

"""The Jellyfin data root each POSIX host uses, keyed by canonical host name."""
_DATA_ROOTS = {
    "MacBook": Path("/Users/Shared/Jellyfin"),
    "NixOS": Path("/var/lib/jellyfin"),
}


def data_root(host: str) -> Path:
    """Return the Jellyfin data root ``host`` uses.

    Raises:
        JellyfinError: When ``host`` declares no Jellyfin data root.
    """
    root = _DATA_ROOTS.get(host)
    if root is None:
        raise jellyfin_accounts.JellyfinError(
            f"no Jellyfin data directory is declared for host {host}"
        )
    return root


def pin_reader(
    root: Path,
    sudo_prefix: Sequence[str] = (),
    *,
    report: stream.Report | None = None,
    stage: str = "post-apply",
    progress: Progress | None = None,
) -> Callable[[Path], Mapping[str, JSON]]:
    """Return the reader that accepts PIN files only below ``root``.

    A direct read is tried first, so the sudo prefix runs only after the host
    denies access to the pin file.
    """

    def read(path: Path) -> Mapping[str, JSON]:
        """Return the parsed pin object at ``path``."""
        if not jellyfin_accounts.within(path, (root,)):
            raise ValueError(f"{path} is outside the Jellyfin data directory {root}")
        try:
            text = _read_text(path)
        except PermissionError:
            if not sudo_prefix:
                raise
            completed = stream.run(
                (*sudo_prefix, "cat", str(path)),
                display=stream.Display.HIDDEN,
                label=stages.JELLYFIN.name,
                reason=stream.HiddenReason.SECRET,
                check=False,
                report=report,
                stage=stage,
                progress=progress,
            )
            if not completed.ok:
                raise PermissionError(f"cannot read {path}") from None
            text = completed.stdout
        return jellyfin_accounts.pin_mapping(text, path)

    return read


def _read_text(path: Path) -> str:
    """Return the text of ``path`` directly, for the elevated fallback to observe."""
    return path.read_text(encoding="utf-8")


def password_reset(
    host: str,
    *,
    sudo_prefix: Sequence[str] = (),
    report: stream.Report | None = None,
    stage: str = "post-apply",
    progress: Progress | None = None,
) -> jellyfin_accounts.PasswordReset:
    """Return the host PIN reader and data roots for ``host``."""
    root = data_root(host)
    return jellyfin_accounts.PasswordReset(
        reader=pin_reader(
            root, sudo_prefix, report=report, stage=stage, progress=progress
        ),
        roots=(root,),
    )


def sync(
    root: Path,
    *,
    sudo_prefix: Sequence[str] = (),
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
        console.say(
            "sops not found in PATH, install sops to sync Jellyfin",
            label=stages.JELLYFIN.name,
        )
        return
    records = _records(_registry(root))
    decrypt = _decryption(root, sops, report=report, stage=stage, progress=progress)
    server = jellyfin_accounts.Server(
        base_url=_base_url(root), authorization=_AUTHORIZATION
    )
    try:
        reset = password_reset(
            env.host_name(),
            sudo_prefix=sudo_prefix,
            report=report,
            stage=stage,
            progress=progress,
        )
        accounts = jellyfin_accounts.accounts(records, root, decrypt=decrypt)
        jellyfin_accounts.sync_accounts(server, accounts, wait=wait, reset=reset)
        declared, credentials = jellyfin_libraries.libraries(
            records, root, decrypt=decrypt
        )
        jellyfin_libraries.provision_libraries(
            server, declared, credentials, wait=wait, reset=reset
        )
    except jellyfin_accounts.JellyfinError as error:
        console.error(str(error), label=stages.JELLYFIN.name)


def _registry(root: Path) -> Mapping[str, JSON]:
    """Return ``root``'s user registry, assembled for this host."""
    try:
        return users.assemble(root, env.host_name())
    except (users.RegistryError, OSError, ValueError) as error:
        console.error(
            f"failed to read the user registry: {error}", label=stages.JELLYFIN.name
        )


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
            label=stages.JELLYFIN.name,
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
