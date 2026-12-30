"""Every importable nucleus Python package is registered in the build metadata.

The build backend's ``module-name`` list names the flat modules the single
``nucleus`` distribution ships, because ``uv_build`` otherwise derives one
UUID-named module from the distribution name. This test discovers every
top-level directory under ``src/`` whose name starts with ``nucleus`` and holds
an ``__init__.py``, so a package missing from that list fails here on every
host without a Nix build.

The flake's ``pythonModules`` list is a separate contract: ``nucleus_nixos`` is
also bundled by ``src/nucleus_nixos/host/desktop.nix`` through ``script-tree.nix``.

Every ``pythonModules`` list is a third contract: each ``script-tree.nix`` call
site copies only the packages it names inline, and the call site that passes
``inherit pythonModules`` copies exactly the flake's own list, so a copied
package whose modules import another repository package must name that package
too, or the store bundle raises ``ModuleNotFoundError`` on the host that runs
it. That scan reads ``import`` and ``from`` statements, so a dynamic
``importlib`` import is outside its reach.
"""

import re
import tomllib
from collections.abc import Iterator, Mapping
from pathlib import Path
from typing import cast

"""Public API of this test module (empty)."""
__all__ = ()

"""The repository root, from this file's location."""
_REPO_ROOT = Path(__file__).resolve().parents[1]

"""The source tree holding the nucleus Python packages."""
_SRC = _REPO_ROOT / "src"

"""The prefix every nucleus package directory carries."""
_PACKAGE_PREFIX = "nucleus"


def _module_names() -> tuple[str, ...]:
    """Return the build backend's declared module names from ``pyproject.toml``."""
    document: Mapping[str, object] = tomllib.loads(
        (_REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8")
    )
    tool = document.get("tool")
    if not isinstance(tool, Mapping):
        raise TypeError("pyproject.toml has no tool table")
    uv = tool.get("uv")
    if not isinstance(uv, Mapping):
        raise TypeError("pyproject.toml has no tool.uv table")
    build_backend = uv.get("build-backend")
    if not isinstance(build_backend, Mapping):
        raise TypeError("pyproject.toml has no tool.uv.build-backend table")
    declared = build_backend.get("module-name")
    if not isinstance(declared, list):
        raise TypeError("pyproject.toml has no build-backend module-name array")
    names: list[str] = []
    for name in declared:
        if not isinstance(name, str):
            raise TypeError("pyproject.toml module-name entry is not a string")
        names.append(name)
    return tuple(names)


def _discovered_packages() -> tuple[str, ...]:
    """Return every ``src/nucleus*`` directory holding an ``__init__.py``."""
    return tuple(
        sorted(
            path.name
            for path in _SRC.iterdir()
            if path.is_dir()
            and path.name.startswith(_PACKAGE_PREFIX)
            and (path / "__init__.py").is_file()
        )
    )


def test_every_discovered_nucleus_package_is_registered() -> None:
    """The registered module names cover every importable nucleus package."""
    assert sorted(_module_names()) == sorted(_discovered_packages())


"""One `script-tree.nix` call site with its declared package names."""
_BUNDLE_SITE = re.compile(
    r"callPackage\s+[^\n]*script-tree\.nix\s*\{\s*pythonModules\s*=\s*\[(.*?)\]\s*;",
    re.DOTALL,
)

"""A quoted package name inside a `pythonModules` list."""
_BUNDLE_NAME = re.compile(r'"([A-Za-z0-9_]+)"')

"""A direct import of another in-repository package, at module level or nested."""
_PACKAGE_IMPORT = re.compile(
    r"^[ \t]*(?:from[ \t]+(nucleus[A-Za-z0-9_]*)|import[ \t]+(nucleus[A-Za-z0-9_]*))",
    re.MULTILINE,
)

"""The flake-level `pythonModules` list that call sites inherit."""
_FLAKE_BUNDLE_SITE = re.compile(
    r"^\s*pythonModules\s*=\s*\[(.*?)\]\s*;", re.DOTALL | re.MULTILINE
)


def _quoted_names(list_body: str) -> tuple[str, ...]:
    """Return the quoted package names in one `pythonModules` list body."""
    # WHY the cast: _BUNDLE_NAME has one capture group, so findall yields plain strings.
    return cast("tuple[str, ...]", tuple(_BUNDLE_NAME.findall(list_body)))


def _declared_bundle_sites() -> Iterator[tuple[Path, tuple[str, ...]]]:
    """Yield each `pythonModules` list with the file that declares it.

    Every `script-tree.nix` call site names its list inline except the one that
    passes `inherit pythonModules`; that one copies the flake's own list, so the
    flake list is a bundle site too.
    """
    for path in sorted(_REPO_ROOT.glob("src/**/*.nix")):
        text = path.read_text(encoding="utf-8")
        for match in _BUNDLE_SITE.finditer(text):
            yield path, _quoted_names(match.group(1))
    flake = _SRC / "flake.nix"
    for match in _FLAKE_BUNDLE_SITE.finditer(flake.read_text(encoding="utf-8")):
        yield flake, _quoted_names(match.group(1))


def _import_closure(
    graph: Mapping[str, frozenset[str]], declared: tuple[str, ...], site: str
) -> frozenset[str]:
    """Return every package reachable from ``declared``, naming ``site`` on a gap."""
    reached: set[str] = set(declared)
    pending = list(declared)
    while pending:
        package = pending.pop()
        imported = graph.get(package)
        if imported is None:
            raise AssertionError(
                f"{site}: declares {package}, which is not a nucleus package under src/"
            )
        for dependency in imported:
            if dependency not in reached:
                reached.add(dependency)
                pending.append(dependency)
    return frozenset(reached)


def _package_imports() -> Mapping[str, frozenset[str]]:
    """Return the in-repository packages each package imports directly."""
    graph: dict[str, frozenset[str]] = {}
    for directory in sorted((_REPO_ROOT / "src").glob("nucleus*")):
        if not directory.is_dir():
            continue
        imported: set[str] = set()
        for source in sorted(directory.rglob("*.py")):
            for match in _PACKAGE_IMPORT.finditer(source.read_text(encoding="utf-8")):
                imported.add(match.group(1) or match.group(2))
        graph[directory.name] = frozenset(imported)
    return graph


def test_script_tree_bundles_are_import_closed() -> None:
    """Every bundle declares the packages its copied modules import."""
    graph = _package_imports()
    sites = tuple(_declared_bundle_sites())
    assert sites, "no script-tree call site found"
    missing_by_site: list[str] = []
    for path, declared in sites:
        site = str(path.relative_to(_REPO_ROOT))
        missing = _import_closure(graph, declared, site) - set(declared)
        if missing:
            missing_by_site.append(
                f"{site}: declares {sorted(declared)}"
                f" but its modules import {sorted(missing)}"
            )
    assert not missing_by_site, "\n".join(missing_by_site)
