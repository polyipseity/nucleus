"""Where ``nucleus update`` reads its host, roots, ages, and pinned paths.

Every resolver here covers a value ``nucleus update`` needs: ``derive_repo_root``,
the host name, ``merge_nix_config``, the release-age lookups, the flake-input
pin, and the Ollama endpoint. ``export_environment`` exports
``NUCLEUS_USER_ROOT``, the one variable the verification probes read.
"""

import hashlib
import os
import shutil
import sys
import time
from collections.abc import Sequence
from pathlib import Path

from nucleus.core import jsonio, nixconf, platform_, repo, roots, stream
from nucleus.core.jsonio import JSON
from nucleus.core.nix import flake_input_nixpkgs_installable
from nucleus.core.platform_ import current_host
from nucleus_update import console, document

"""Public API of this module."""
__all__ = (
    "available",
    "cutoff_stamp",
    "environment",
    "export_environment",
    "host_name",
    "merge_nix_config",
    "nixpkgs_pin",
    "now",
    "ollama_host",
    "release_age",
    "release_age_any",
    "repository_root",
    "require_command",
    "sha256_of_file",
    "updated_stamp",
    "user_root",
)

"""The environment variable that overrides the Ollama endpoint."""
_OLLAMA_HOST_ENV = "NUCLEUS_OLLAMA_HOST"

"""The environment variable that overrides every release-age threshold."""
_MINIMUM_RELEASE_AGE_ENV = "MINIMUM_RELEASE_AGE"

"""The environment variable that carries the pinned nixpkgs profile to Nix children."""
_PIN_ENV = "NUCLEUS_FLAKE_INPUTS_NIXPKGS"

"""The environment variable that relocates the release-age registry."""
_RELEASE_AGES_ENV = "NUCLEUS_RELEASE_AGES_FILE"

"""The release-age registry, relative to the checkout."""
# check-suppress:config-method: read at runtime to bound how new an input may
# be; the file is never deployed to a host path, so no deployment method applies.
_RELEASE_AGES_FILE = Path("src") / "nucleus_check" / "release-ages.json"

"""The threshold a missing or malformed release-age entry falls back to."""
_DEFAULT_RELEASE_AGE = 432000

"""The default Ollama endpoint when the service registry names none."""
_DEFAULT_OLLAMA_HOST = "127.0.0.1:11434"


def repository_root() -> Path:
    """Return the live checkout ``derive_repo_root`` resolved."""
    try:
        return repo.repository_root()
    except repo.RepositoryError as error:
        raise console.UpdateError(str(error)) from error


def host_name() -> str:
    """Return the canonical host name, preferring ``NUCLEUS_HOST``."""
    return platform_.host_name()


def user_root() -> Path:
    """Return the USER data root :func:`nucleus.core.roots.user_root` defines.

    WHY: every host's native root is already declared once in
    :mod:`nucleus.core.roots`; a second copy here would disagree with it the
    moment a host is added.
    """
    return roots.user_root(current_host())


def export_environment() -> None:
    """Export ``NUCLEUS_USER_ROOT`` when unset, so every child resolves one root."""
    if roots.USER_ROOT_ENV not in os.environ:
        os.environ[roots.USER_ROOT_ENV] = str(user_root())


def merge_nix_config() -> str:
    """Return ``NIX_CONFIG`` with automatic GC disabled."""
    return nixconf.nix_config(os.environ.get("NIX_CONFIG"))


def require_command(name: str) -> None:
    """Abandon the run when ``name`` resolves from no directory on ``PATH``."""
    if shutil.which(name) is None:
        console.error(f"{name} is required but was not found in PATH")


def available(name: str) -> bool:
    """Return whether ``name`` resolves from a directory on ``PATH``."""
    return shutil.which(name) is not None


def environment(**overrides: str) -> dict[str, str]:
    """Return this process's environment with ``overrides`` applied.

    A child that needs one extra variable gets the whole inherited set, so
    ``nucleus.core.stream.run`` receives a complete environment.
    """
    merged = dict(os.environ)
    merged.update(overrides)
    return merged


def release_age(root: Path, *chain: str, default: int = _DEFAULT_RELEASE_AGE) -> int:
    """Return ``minimumReleaseAge`` at ``chain``, or ``default`` when it is absent.

    ``None``, booleans, and non-integer values are treated as absent, and a
    missing or malformed file falls back to the same default.
    """
    value = _release_value(root, chain)
    return default if value is None else value


def release_age_any(
    root: Path,
    chains: Sequence[Sequence[str]],
    *,
    default: int = _DEFAULT_RELEASE_AGE,
) -> int:
    """Return the first present release age among ``chains``, else ``default``.

    The chains are read in order, so the ``pi`` pins fall back to the ``bun``
    threshold when ``pi`` declares none.
    """
    for chain in chains:
        value = _release_value(root, chain)
        if value is not None:
            return value
    return default


def _release_value(root: Path, chain: Sequence[str]) -> int | None:
    """Return the registry's number at ``chain``, or ``None`` when absent or unusable."""
    path = Path(os.environ.get(_RELEASE_AGES_ENV, root / _RELEASE_AGES_FILE))
    try:
        value = jsonio.read(path)
    except OSError, ValueError:
        return None
    for key in chain:
        value = document.member(value, key)
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value


def now() -> int:
    """Return the current Unix time in whole seconds."""
    return int(time.time())


def updated_stamp() -> str:
    """Return the current UTC timestamp in ``%Y-%m-%dT%H:%M:%SZ`` format."""
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now()))


def cutoff_stamp(threshold: int) -> str:
    """Return the UTC timestamp ``threshold`` seconds before now."""
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now() - threshold))


def nixpkgs_pin(root: Path) -> str:
    """Return the flake-locked nixpkgs path or the ``NUCLEUS_FLAKE_INPUTS_NIXPKGS`` override.

    ``nucleus.core.nix.flake_input_nixpkgs_installable`` supplies the
    installable. Raise ``UpdateError`` when ``nix`` is missing from PATH, the
    ``nix eval`` fails, or its eval returns empty output, naming the installable
    in each eval failure.
    """
    pinned = os.environ.get(_PIN_ENV)
    if bool(pinned):
        return pinned
    if not available("nix"):
        raise console.UpdateError(
            "cannot resolve the flake-locked nixpkgs path: nix was not found in PATH"
        )
    installable = flake_input_nixpkgs_installable(root)
    completed = stream.run(
        ("nix", "eval", "--raw", "--impure", installable),
        display=stream.Display.LIVE,
        label="update",
        check=False,
        out=sys.stderr,
        err=sys.stderr,
    )
    if not completed.ok:
        detail = completed.stderr.strip() or str(completed.returncode)
        raise console.UpdateError(
            f"cannot resolve the flake-locked nixpkgs path from {installable}: {detail}"
        )
    if not completed.stdout.strip():
        raise console.UpdateError(
            f"cannot resolve the flake-locked nixpkgs path from {installable}: empty output"
        )
    return completed.stdout.rstrip("\n")


def ollama_host(root: Path) -> str:
    """Return the Ollama endpoint the registry declares, or the default.

    A missing component in ``.ollama.network.default`` renders as ``null``, so an
    absent host or port yields ``null:null``; only an unreadable registry takes
    the hard-coded default.
    """
    override = os.environ.get(_OLLAMA_HOST_ENV)
    if bool(override):
        return override
    path = root / "src" / "nucleus_svc" / "services.json"
    try:
        services = jsonio.read(path)
    except OSError, ValueError:
        return _DEFAULT_OLLAMA_HOST
    network = document.member(document.member(services, "ollama"), "network")
    default = document.member(network, "default")
    return (
        f"{_jq_text(document.member(default, 'host'))}:"
        f"{_jq_text(document.member(default, 'port'))}"
    )


def sha256_of_file(path: Path) -> str:
    """Return the SHA-256 of ``path`` as lowercase hex."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _jq_text(value: JSON) -> str:
    """Render ``value`` for endpoint interpolation, including ``null``."""
    match value:
        case None:
            return "null"
        case bool():
            return "true" if value else "false"
        case str():
            return value
        case int() | float():
            return str(value)
        case _:
            return jsonio.dumps(value).rstrip("\n")
