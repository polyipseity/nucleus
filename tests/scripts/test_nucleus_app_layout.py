"""Layout and registration tests for the one built nucleus package.

One build proves the shared ``$out`` layout: a single ``nucleus`` executable
under ``$out/bin``, the ``$out/src`` script tree symlink, every Python package
that executable may import, and bundled bash shebangs. Registration tests
prove the flake exposes that one package and one app for every host, and that
no ``nucleus-<command>`` package remains.
"""

import json
import os
import re
import sys
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import cast

import pytest

from tests.scripts_support import REPO_ROOT, capture, require_tool

"""Public API of this test module (empty)."""
__all__ = ()

"""Nix is unavailable on Windows."""
pytestmark = pytest.mark.skipif(
    sys.platform == "win32",
    reason="Nix is unavailable on Windows",
)

"""The only nucleus package this suite builds."""
_SAMPLE_PACKAGE = "nucleus"

"""The runtime-free layout variant this suite builds."""
_SAMPLE_ATTR = "nucleus.passthru.layout"

"""The script tree entries that must not appear in the shared tree."""
_FORBIDDEN_TREE_ENTRIES = ("hosts", "modules", "platforms")

"""Python packages outside the command apps that the one binary imports."""
_HIDDEN_MODULES = (
    "nucleus",
    "nucleus_integrations",
    "nucleus_macos",
    "nucleus_windows",
)

"""The flake expression that returns every nucleus package's derivation path."""
_PACKAGE_DERIVATIONS_APPLY = (
    "ps: builtins.mapAttrs (name: pkg: pkg.drvPath) "
    "(builtins.listToAttrs (map "
    "(name: { inherit name; value = ps.${name}; }) "
    '(builtins.filter (name: name == "nucleus") '
    "(builtins.attrNames ps))))"
)

"""The flake expression that returns every nucleus package name."""
_PACKAGE_NAMES_APPLY = (
    'ps: builtins.filter (name: builtins.match "nucleus(-[a-z]+)*" name != null) '
    "(builtins.attrNames ps)"
)

"""The flake expression that returns every nucleus app name."""
_APP_NAMES_APPLY = (
    'apps: builtins.filter (name: builtins.match "nucleus(-[a-z]+)*" name != null) '
    "(builtins.attrNames apps)"
)


@dataclass(frozen=True, slots=True)
class _Sample:
    """The built sample package's output path, derivation, and script tree."""

    out: Path
    drv: str
    tree: Path


def _first_line(path: Path) -> str:
    """Return a file's first line, or an empty string when it has none."""
    lines = path.read_text(encoding="utf-8").splitlines()
    return lines[0] if lines else ""


def _nix_store_references(derivation: str) -> tuple[str, ...]:
    """Return the store references of ``derivation``."""
    nix_store = require_tool("nix-store")
    completed = capture(
        (nix_store, "-q", "--references", derivation),
        cwd=REPO_ROOT,
    )
    assert completed.returncode == 0, (
        f"nix-store -q --references {derivation} failed: {completed.stderr.strip()}"
    )
    return tuple(line for line in completed.stdout.splitlines() if line)


def _script_trees(derivation: str) -> tuple[str, ...]:
    """Return the shared script-tree derivations referenced by ``derivation``."""
    return tuple(
        reference
        for reference in _nix_store_references(derivation)
        if reference.endswith("nucleus-script-tree.drv")
    )


def _current_system() -> str:
    """Return the running Nix system."""
    nix = require_tool("nix")
    completed = capture(
        (nix, "eval", "--raw", "--impure", "--expr", "builtins.currentSystem"),
        cwd=REPO_ROOT,
    )
    assert completed.returncode == 0, (
        "the running Nix system is readable: nix eval builtins.currentSystem failed"
    )
    return completed.stdout.strip()


def _eval_names(attr: str, apply: str) -> tuple[str, ...]:
    """Return nucleus names selected from one flake attribute."""
    nix = require_tool("nix")
    system = _current_system()
    completed = capture(
        (nix, "eval", "--json", f"./src#{attr}.{system}", "--apply", apply),
        cwd=REPO_ROOT,
    )
    assert completed.returncode == 0, (
        f"flake {attr} names are readable: nix eval ./src#{attr}.{system} failed"
    )
    parsed: object = json.loads(completed.stdout)
    assert isinstance(parsed, list) and all(isinstance(name, str) for name in parsed), (
        f"flake {attr} names are not a string list"
    )
    return tuple(cast("list[str]", parsed))


def _nucleus_package_names() -> tuple[str, ...]:
    """Return every nucleus-named package the flake exports."""
    return _eval_names("packages", _PACKAGE_NAMES_APPLY)


def _nucleus_app_names() -> tuple[str, ...]:
    """Return every nucleus-named app the flake exports."""
    return _eval_names("apps", _APP_NAMES_APPLY)


def _command_modules() -> tuple[str, ...]:
    """Return the Python package names for every command in the CLI spec."""
    spec = json.loads(
        (REPO_ROOT / "src/modules/completions/nucleus-cli-spec.json").read_text(
            encoding="utf-8"
        )
    )
    apps = cast("Mapping[str, object]", spec).get("apps")
    assert isinstance(apps, list) and apps, "the CLI spec lists its command apps"
    names: list[str] = []
    for entry in cast("list[object]", apps):
        app = cast("Mapping[str, object]", entry)
        name = app.get("name")
        assert isinstance(name, str) and name, (
            f"CLI spec app name is not text: {name!r}"
        )
        names.append("nucleus_" + name.replace("-", "_"))
    return tuple(sorted(set(names)))


def _package_derivations() -> dict[str, str]:
    """Return the nucleus package's derivation path."""
    nix = require_tool("nix")
    system = _current_system()
    completed = capture(
        (
            nix,
            "eval",
            "--json",
            f"./src#packages.{system}",
            "--apply",
            _PACKAGE_DERIVATIONS_APPLY,
        ),
        cwd=REPO_ROOT,
    )
    assert completed.returncode == 0, (
        "flake package derivations are readable: "
        f"nix eval ./src#packages.{system} failed"
    )
    parsed: object = json.loads(completed.stdout)
    assert isinstance(parsed, Mapping), "flake package derivations are not an object"
    result: dict[str, str] = {}
    for name, value in cast("Mapping[str, object]", parsed).items():
        assert isinstance(name, str) and isinstance(value, str), (
            f"unexpected package derivation entry {name!r}: {value!r}"
        )
        result[name] = value
    return result


@pytest.fixture(scope="module")
def sample() -> _Sample:
    """Build the runtime-free layout variant once and return its store paths."""
    nix = require_tool("nix")
    completed = capture(
        (nix, "build", "--no-link", "--json", f"./src#{_SAMPLE_ATTR}"),
        cwd=REPO_ROOT,
    )
    assert completed.returncode == 0, (
        f"nix build ./src#{_SAMPLE_ATTR} failed: {completed.stderr.strip()}"
    )
    parsed: object = json.loads(completed.stdout)
    assert isinstance(parsed, list) and parsed, (
        f"nix build ./src#{_SAMPLE_ATTR} returned no build result"
    )
    first = parsed[0]
    assert isinstance(first, Mapping), "nix build result is not an object"
    entry = cast("Mapping[str, object]", first)
    outputs = entry.get("outputs")
    assert isinstance(outputs, Mapping), "nix build result has no outputs object"
    out = cast("Mapping[str, object]", outputs).get("out")
    drv = entry.get("drvPath")
    assert isinstance(out, str) and isinstance(drv, str), (
        "nix build result is missing its output path or derivation"
    )
    out_path = Path(out)
    return _Sample(out=out_path, drv=drv, tree=(out_path / "src").resolve())


@pytest.fixture(scope="module")
def app_derivations() -> dict[str, str]:
    """Return the nucleus package's derivation path."""
    return _package_derivations()


def test_sample_out_src_is_symlink(sample: _Sample) -> None:
    """The built package's $out/src is a symlink to the shared tree."""
    out_src = sample.out / "src"
    assert out_src.is_symlink() and out_src.exists(), (
        f"{_SAMPLE_PACKAGE}: $out/src is a symlink: missing or not a symlink"
    )


def test_sample_bin_holds_only_the_nucleus_executable(sample: _Sample) -> None:
    """The built package exposes one binary and no nucleus-<command> sibling."""
    entries = sorted(path.name for path in (sample.out / "bin").iterdir())
    assert entries == ["nucleus"], f"$out/bin must hold only nucleus, found {entries}"


def test_sample_python_packages_importable(sample: _Sample) -> None:
    """The bundled tree carries the command and hidden-route packages."""
    modules = sorted({*_command_modules(), *_HIDDEN_MODULES})
    missing = [
        f"src/{module}"
        for module in modules
        if not (sample.tree / module / "__init__.py").is_file()
    ]
    assert not missing, "the script tree lacks importable packages: " + ", ".join(
        missing
    )


def test_sample_bash_guard_present(sample: _Sample) -> None:
    """The bundled tree carries the shared bash guard."""
    assert (sample.out / "src/scripts/lib/bash-guard.sh").exists(), (
        f"{_SAMPLE_PACKAGE}: $out/src/scripts/lib/bash-guard.sh present: missing"
    )


def test_script_tree_has_no_whole_src_input(sample: _Sample) -> None:
    """The script tree derivation does not reference a whole-src input."""
    refs = _nix_store_references(sample.drv)
    whole = tuple(
        ref for ref in refs if re.search(r"/[0-9a-z]{32}-src$", ref) is not None
    )
    assert not whole, "script tree has no whole-src/ input: " + "\n".join(whole)


def test_script_tree_bundles_scripts_and_named_packages_only(sample: _Sample) -> None:
    """The script tree carries no hosts, modules, or platforms."""
    bundled = "".join(
        f" src/{extra}"
        for extra in _FORBIDDEN_TREE_ENTRIES
        if (sample.tree / extra).exists()
    )
    assert not bundled, (
        f"script tree bundles scripts and named packages only: present:{bundled}"
    )


def test_no_bundled_shell_script_keeps_env_bash_shebang(sample: _Sample) -> None:
    """No bundled *.sh keeps the unpinned env shebang."""
    bad: list[str] = []
    for directory, _directory_names, file_names in os.walk(
        sample.tree, followlinks=True
    ):
        for name in file_names:
            if not name.endswith(".sh"):
                continue
            path = Path(directory) / name
            if _first_line(path) == "#!/usr/bin/env bash":
                bad.append(f"still env-bash: {path}")
    assert not bad, (
        "no bundled *.sh starts with #!/usr/bin/env bash: found at least one:\n"
        + "\n".join(bad)
    )


def test_sample_wrapper_uses_store_bash_and_dispatches_store(sample: _Sample) -> None:
    """The binary starts with store bash and calls nucleus.store."""
    wrapper = sample.out / "bin" / "nucleus"
    assert wrapper.is_file(), f"sample {wrapper} exists as nucleus: missing"
    first = _first_line(wrapper)
    assert re.fullmatch(r"#!/nix/store/.*-bash-.*/bin/bash", first), (
        f"sample {wrapper} uses store bash: got: {first}"
    )
    body = wrapper.read_text(encoding="utf-8")
    assert "from nucleus.store import main" in body, (
        "the nucleus wrapper dispatches through nucleus.store"
    )


def test_flake_exports_one_nucleus_package_and_no_command_package() -> None:
    """Only the nucleus package and its manifest package remain."""
    names = _nucleus_package_names()
    assert names == ("nucleus", "nucleus-apps"), (
        "flake packages expose nucleus and the manifest only, found: "
        + ", ".join(names)
    )


def test_flake_apps_expose_only_the_one_nucleus_app() -> None:
    """The flake apps have one nucleus entry, not per-command apps."""
    names = _nucleus_app_names()
    assert names == ("nucleus",), "flake apps expose only nucleus, found: " + ", ".join(
        names
    )


def test_registered_package_is_registered(app_derivations: dict[str, str]) -> None:
    """The flake package listing yields the one nucleus package."""
    assert app_derivations, "the nucleus package is registered in the flake"


def test_registered_package_uses_the_one_app_builder(
    app_derivations: dict[str, str],
) -> None:
    """The registered package's derivation name matches the shared builder."""
    failures: list[str] = []
    for name, drv in app_derivations.items():
        expected = "nucleus-nucleus-app"
        basename = drv.rsplit("/", maxsplit=1)[-1]
        drv_name = basename.split("-", maxsplit=1)[1] if "-" in basename else basename
        drv_name = drv_name.removesuffix(".drv")
        if name != _SAMPLE_PACKAGE or drv_name != expected:
            failures.append(
                f"{name}: built by writeNucleusShellApplication: "
                f"derivation is {drv_name}, not {expected}"
            )
    assert not failures, "\n".join(failures)


def test_registered_package_links_one_shared_script_tree(
    app_derivations: dict[str, str],
) -> None:
    """The nucleus package links exactly one shared script tree."""
    [drv] = tuple(app_derivations.values())
    trees = _script_trees(drv)
    assert len(trees) == 1, "one nucleus package links exactly one script tree"


def test_registered_package_tree_carries_every_python_package(
    app_derivations: dict[str, str],
) -> None:
    """The linked script tree carries every command and hidden-route package."""
    [drv] = tuple(app_derivations.values())
    trees = _script_trees(drv)
    assert len(trees) == 1, "one nucleus package links exactly one script tree"
    refs = _nix_store_references(trees[0])
    modules = sorted({*_command_modules(), *_HIDDEN_MODULES})
    missing = [
        module
        for module in modules
        if not any(
            re.search(rf"/[0-9a-z]{{32}}-{re.escape(module)}$", ref) for ref in refs
        )
    ]
    assert not missing, (
        "the script tree carries every command package: missing " + ", ".join(missing)
    )
