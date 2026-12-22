"""Every importable nucleus Python package is registered in the build metadata.

The build backend's ``module-name`` list names the flat modules the single
``nucleus`` distribution ships, because ``uv_build`` otherwise derives one
UUID-named module from the distribution name. This test discovers every
top-level directory under ``src/`` whose name starts with ``nucleus`` and holds
an ``__init__.py``, so a package missing from that list fails here on every
host without a Nix build.

The flake's ``pythonModules`` list is a separate contract: ``nucleus_nixos`` is
also bundled by ``src/nucleus_nixos/host/desktop.nix`` through ``script-tree.nix``.
"""

import tomllib
from collections.abc import Mapping
from pathlib import Path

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
