"""Where ``nucleus update`` reads its host, roots, ages, and pinned paths.

Every resolver here mirrors a helper ``scripts/update.sh`` sourced from
``src/scripts/lib/lib.sh``: ``derive_repo_root``, ``resolve_nucleus_host``,
``merge_nix_config``, the release-age lookups, the flake-input pin, and the
Ollama endpoint. ``export_environment`` reproduces the one variable ``lib.sh``
exports and the verification probes read.
"""

import hashlib
import os
import shutil
import sys
import time
from collections.abc import Mapping, Sequence
from pathlib import Path

from nucleus.core import jsonio, process, repo, roots
from nucleus.core.jsonio import JSON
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

"""The environment variable that overrides the recorded host name."""
_HOST_ENV = "NUCLEUS_HOST"

"""The environment variable that relocates the USER root."""
_USER_ROOT_ENV = "NUCLEUS_USER_ROOT"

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
_RELEASE_AGES_FILE = Path("src") / "modules" / "configs" / "release-ages.json"

"""The base Nix configuration ``merge_nix_config`` appends ``min-free = 0`` to."""
_NIX_CONFIG_BASE = "experimental-features = nix-command flakes"

"""The line that disables Nix automatic GC."""
_NIX_CONFIG_MIN_FREE = "min-free = 0"

"""The ``<nixpkgs>`` path used when the flake-input eval yields nothing."""
_PLACEHOLDER_NIXPKGS = "/nix/store/placeholder-nixpkgs"

"""The eval installable the shell asked for; ``lib.sh``'s own spelling."""
_PIN_INSTALLABLE = "#{self.flakeInputs.nixpkgs.outPath}"

"""The threshold a missing or malformed release-age entry falls back to."""
_DEFAULT_RELEASE_AGE = 432000

"""The default Ollama endpoint when the service registry names none."""
_DEFAULT_OLLAMA_HOST = "127.0.0.1:11434"

"""The host keys ``resolve_nucleus_host`` maps ``uname -s`` to."""
_HOST_KEYS: Mapping[str, str] = {"darwin": "MacBook", "linux": "NixOS"}


def repository_root() -> Path:
    """Return the live checkout ``derive_repo_root`` resolved."""
    try:
        return repo.repository_root()
    except repo.RepositoryError as error:
        raise console.UpdateError(str(error)) from error


def host_name() -> str:
    """Return the host name ``resolve_nucleus_host`` reports."""
    override = os.environ.get(_HOST_ENV)
    if override:
        return override
    return _HOST_KEYS.get(sys.platform, "Unknown")


def user_root() -> Path:
    """Return the USER data root ``lib.sh`` exports, honouring its override.

    WHY: every host's native root is already declared once in
    :mod:`nucleus.core.roots`; a second copy here would disagree with it the
    moment a host is added.
    """
    override = os.environ.get(_USER_ROOT_ENV)
    if override:
        return Path(override)
    return roots.defaults(current_host()).user


def export_environment() -> None:
    """Export ``NUCLEUS_USER_ROOT`` when unset, as sourcing ``lib.sh`` does."""
    if _USER_ROOT_ENV not in os.environ:
        os.environ[_USER_ROOT_ENV] = str(user_root())


def merge_nix_config(base: str = _NIX_CONFIG_BASE) -> str:
    """Return ``NIX_CONFIG`` with automatic GC disabled, as ``merge_nix_config`` does."""
    current = os.environ.get("NIX_CONFIG")
    if current:
        return f"{current}\n{base}\n{_NIX_CONFIG_MIN_FREE}"
    return f"{base}\n{_NIX_CONFIG_MIN_FREE}"


def require_command(name: str) -> None:
    """Abandon the run when ``name`` resolves from no directory on ``PATH``."""
    if shutil.which(name) is None:
        console.error(f"{name} is required but was not found in PATH")


def available(name: str) -> bool:
    """Return whether ``name`` resolves from a directory on ``PATH``."""
    return shutil.which(name) is not None


def environment(**overrides: str) -> dict[str, str]:
    """Return this process's environment with ``overrides`` applied.

    ``nucleus.core.process.run`` replaces the child environment rather than
    merging into it, so a child that needs one extra variable gets the whole
    inherited set.
    """
    merged = dict(os.environ)
    merged.update(overrides)
    return merged


def release_age(root: Path, *chain: str, default: int = _DEFAULT_RELEASE_AGE) -> int:
    """Return ``minimumReleaseAge`` at ``chain``, or ``default`` when it is absent.

    The shell read the registry with ``jq`` and fell back with ``//``, which
    treats ``null`` and ``false`` as absent too; a missing or malformed file
    falls back to the same default.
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

    ``jq``'s ``//`` chain read one section before another, which is what lets
    the ``pi`` pins fall back to the ``bun`` threshold when ``pi`` declares none.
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
    """Return the UTC timestamp ``date -u +%Y-%m-%dT%H:%M:%SZ`` produced."""
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now()))


def cutoff_stamp(threshold: int) -> str:
    """Return the UTC timestamp ``threshold`` seconds before now."""
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now() - threshold))


def nixpkgs_pin() -> str:
    """Return the flake-locked nixpkgs path, or the placeholder the shell used.

    WHY the fallback: the shell wrapped this eval in ``$(... || echo
    /nix/store/placeholder-nixpkgs)``, and a flake-ref build never reads
    ``<nixpkgs>``; the eval is a hint, so its failure is not an update failure.
    """
    pinned = os.environ.get(_PIN_ENV)
    if pinned:
        return pinned
    if not available("nix"):
        return _PLACEHOLDER_NIXPKGS
    completed = process.run(
        ("nix", "eval", "--raw", "--impure", _PIN_INSTALLABLE), check=False
    )
    if completed.ok and completed.stdout:
        return completed.stdout.rstrip("\n")
    return _PLACEHOLDER_NIXPKGS


def ollama_host(root: Path) -> str:
    """Return the Ollama endpoint the registry declares, or the shell's default.

    ``jq`` interpolated ``.ollama.network.default`` and printed ``null`` for a
    missing component, so an absent path yields ``null:null`` exactly as it did
    there; only an unreadable registry takes the hard-coded default.
    """
    override = os.environ.get(_OLLAMA_HOST_ENV)
    if override:
        return override
    path = root / "src" / "modules" / "services.json"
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
    """Return the SHA-256 of ``path`` as lowercase hex, as ``sha256_of_file`` did."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _jq_text(value: JSON) -> str:
    """Render ``value`` the way ``jq`` interpolation does, including ``null``."""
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
