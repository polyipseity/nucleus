"""The harness model slots, merged by the module that already owns the merge.

This module is the front door to :mod:`nucleus.core.merge_harness_models`
for both hosts: it reads the registry, resolves every harness's config path for
its host, creates the containing directory, and calls the merge in process with
one ``--harness`` per installed target.

The merge itself is invoked here, so the payload shape has one owner. What lives
here is the path resolution and the decision to create a missing install
directory: the registry row is the declaration of intent, so a missing directory
must not silently downgrade a managed harness to an unmanaged one. Activation
hands this step the flake's read-only store snapshot, while the payload files the
merge reads are edited in the checkout, so ``converge_live`` resolves the
checkout and the merge reads the payloads from there.
"""

import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import cast

from nucleus.core import jsonio, merge_harness_models, output, repo
from nucleus.core.jsonio import JSON
from nucleus.core.output import Level

"""Public API of this module."""
__all__ = ("HarnessModelsError", "config_paths", "converge", "converge_live")

"""The command every reported line carries."""
_LABEL = "harness-models"

"""The registry naming every harness and its config path."""
_REGISTRY = Path("src", "nucleus_utils", "configs", "harness-models.json")


class HarnessModelsError(RuntimeError):
    """A harness path could not be resolved or the merge failed."""


@dataclass(frozen=True, slots=True)
class Harness:
    """One registry row: the harness id and where its config belongs."""

    name: str
    """The harness id, such as ``pi``."""

    path: Path
    """The absolute path of its config file, already resolved."""


def config_paths(
    registry: Mapping[str, JSON], host: str, home: Path
) -> tuple[Harness, ...]:
    """Return each harness's config path, resolved for ``host``.

    A ``path`` that is a string applies to every host; an object is split by host
    key, and a host it does not name is an error rather than a skip, because a
    missing path would leave that harness silently unmanaged.

    Raises:
        HarnessModelsError: When a row names no path for ``host`` or declares no
            ``harness`` id.
    """
    raw = registry.get("harnesses")
    if not isinstance(raw, list):
        raise HarnessModelsError("registry declares no harnesses list")
    resolved: list[Harness] = []
    for entry in raw:
        if not isinstance(entry, Mapping):
            raise HarnessModelsError(f"registry row is not an object: {entry!r}")
        row = dict(entry)
        name = row.get("harness")
        if not isinstance(name, str) or not name:
            raise HarnessModelsError(f"registry row carries no harness id: {entry!r}")
        configured = _configured(row.get("path"), name, host)
        resolved.append(Harness(name=name, path=_expand(configured, home)))
    return tuple(resolved)


def _configured(declared: JSON, name: str, host: str) -> str:
    """Return the path string a row declares for ``host``.

    Raises:
        HarnessModelsError: When the row is neither a string nor an object, or the
            object names no path for ``host``.
    """
    if isinstance(declared, str):
        if not declared.strip():
            raise HarnessModelsError(
                f"harness {name} has no config path for host {host}"
            )
        return declared
    if isinstance(declared, Mapping):
        value = dict(declared).get(host)
        if not isinstance(value, str) or not value.strip():
            raise HarnessModelsError(
                f"harness {name} has no config path for host {host}"
            )
        return value
    raise HarnessModelsError(f"harness {name} declares no config path")


def _expand(configured: str, home: Path) -> Path:
    """Return ``configured`` as an absolute path, expanding a leading ``~/``.

    Raises:
        HarnessModelsError: When the path has no expansion and is not absolute,
            because a relative registry path would resolve against the cwd.
    """
    if configured.startswith("~/"):
        return home / configured[2:]
    path = Path(configured)
    # A drive-letter path is absolute to Windows and not to ``Path`` on a POSIX
    # host, so the colon is what tells the two apart here.
    if not path.is_absolute() and not _windows_absolute(configured):
        raise HarnessModelsError(
            f"config path {configured!r} is neither absolute nor below the profile"
        )
    return path


def _windows_absolute(configured: str) -> bool:
    """Answer whether ``configured`` names a drive-letter absolute path."""
    head, _, tail = configured.partition(":")
    return len(head) == 1 and head.isalpha() and tail.startswith(("\\", "/"))


def converge(
    repo_root: Path,
    host: str,
    home: Path,
    *,
    enabled: bool,
    master_key_file: Path | None = None,
    run: Callable[[Sequence[str]], int] | None = None,
) -> None:
    """Create each harness's config directory, then merge its model slots.

    ``run`` is injected so the merge's argv is testable without touching the
    configured harness configs; it receives the merge CLI arguments and returns
    the exit status.

    Raises:
        HarnessModelsError: When the registry is missing, or the merge exits
            non-zero. A missing harness config is never silently skipped.
    """
    if not enabled:
        _report(Level.NOTICE, "disabled - skipping harness model provisioning")
        return
    registry_path = repo_root / _REGISTRY
    if not registry_path.is_file():
        raise HarnessModelsError(f"registry not found: {registry_path}")
    registry = jsonio.read(registry_path)
    if not isinstance(registry, Mapping):
        raise HarnessModelsError(f"registry is not an object: {registry_path}")
    harnesses = config_paths(cast("Mapping[str, JSON]", registry), host, home)
    for harness in harnesses:
        harness.path.parent.mkdir(parents=True, exist_ok=True)
    if not harnesses:
        _report(
            Level.NOTICE,
            "no installed harness config directories; skipped provisioning",
        )
        return
    argv = [
        "--registry",
        str(registry_path),
        "--repo-root",
        str(repo_root),
        "--home",
        str(home),
        "--host",
        host,
    ]
    if master_key_file is not None:
        argv.extend(["--litellm-master-key-file", str(master_key_file)])
    for harness in harnesses:
        argv.extend(["--harness", harness.name])
    merge = merge_harness_models.merge if run is None else run
    code = merge(argv)
    if code != 0:
        raise HarnessModelsError(f"merge-harness-models exited {code}")
    _report(Level.NOTICE, f"merged model slots for {len(harnesses)} harness(es)")


def converge_live(
    repo_root: Path,
    host: str,
    home: Path,
    *,
    enabled: bool,
    master_key_file: Path | None = None,
    run: Callable[[Sequence[str]], int] | None = None,
) -> None:
    """Merge the live checkout's model slots, whatever root activation passes.

    WHY the checkout: activation hands this step the flake's ``repoRoot``, a
    read-only store snapshot, while the payloads the merge reads are edited in
    the checkout, so the live root is resolved here rather than by each front
    door. ``repo_root`` is load-bearing: it is the declared root, and
    ``repo.live_root`` takes it as the input to its resolution.

    Raises:
        HarnessModelsError: When the checkout cannot be resolved, the registry is
            missing, or the merge exits non-zero.
    """
    try:
        checkout = repo.live_root(repo_root)
    except repo.RepositoryError as cause:
        # WHY translated: an unresolvable checkout is this step's own failure, so
        # the front door reports one labelled line rather than a traceback.
        raise HarnessModelsError(str(cause)) from cause
    converge(
        checkout,
        host,
        home,
        enabled=enabled,
        master_key_file=master_key_file,
        run=run,
    )


def _report(level: Level | None, message: str) -> None:
    """Write one console line for ``message``."""
    output.emit(
        _LABEL,
        message,
        level=level,
        palette=output.palette(),
        stdout=sys.stdout,
        stderr=sys.stderr,
    )
