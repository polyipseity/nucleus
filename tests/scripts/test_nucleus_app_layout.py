"""Layout and registration tests for the built nucleus applications.

One built app proves the shared ``$out`` layout, the derivation graph pins
every registered command to that builder and to its own Python package, the
script tree's input set stays narrow, and bundled bash shebangs are pinned.

WHY one build: writeNucleusShellApplication is the only builder that produces
a nucleus executable and mkNucleusApps is the only registration, so the
``$out/bin`` entry, the ``$out/src`` symlink, and the bundled tree belong to
the builder rather than to an app. A second builder or an app-specific wrapper
would make one sample insufficient; building every command instead asked the
store for each app's runtimeInputs closure to check four paths per app.
Registration tests read, per app, the same derivations a build would consume.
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

"""The only app this suite builds."""
_SAMPLE_PACKAGE = "nucleus-gc"

"""The script tree entries that must not appear in the shared tree."""
_FORBIDDEN_TREE_ENTRIES = (
    "hosts",
    "modules",
    "platforms",
    "nucleus_apply",
    "nucleus_bootstrap",
    "nucleus_utils",
)

"""The flake expression that maps each registered package to its drvPath."""
_PACKAGE_DERIVATIONS_APPLY = (
    "ps: builtins.mapAttrs (name: pkg: pkg.drvPath) "
    "(builtins.listToAttrs (map "
    "(name: { inherit name; value = ps.${name}; }) "
    "(builtins.filter "
    '(name: name != "nucleus-apps" && '
    'builtins.match "nucleus-[a-z]+(-[a-z]+)*" name != null) '
    "(builtins.attrNames ps))))"
)


@dataclass(frozen=True, slots=True)
class _Sample:
    """The built sample app's output path, derivation, and script tree."""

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


def _package_derivations() -> dict[str, str]:
    """Return every registered nucleus-* package's derivation path."""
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
    """Build the sample app once and return its store paths."""
    nix = require_tool("nix")
    completed = capture(
        (nix, "build", "--no-link", "--json", f"./src#{_SAMPLE_PACKAGE}"),
        cwd=REPO_ROOT,
    )
    assert completed.returncode == 0, (
        f"nix build ./src#{_SAMPLE_PACKAGE} failed: {completed.stderr.strip()}"
    )
    parsed: object = json.loads(completed.stdout)
    assert isinstance(parsed, list) and parsed, (
        f"nix build ./src#{_SAMPLE_PACKAGE} returned no build result"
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
    """Return every registered nucleus-* package's derivation path."""
    return _package_derivations()


def test_sample_out_src_is_symlink(sample: _Sample) -> None:
    """The built app's $out/src is a symlink to the shared tree."""
    out_src = sample.out / "src"
    assert out_src.is_symlink() and out_src.exists(), (
        f"{_SAMPLE_PACKAGE}: $out/src is a symlink: missing or not a symlink"
    )


def test_sample_entry_command_exists(sample: _Sample) -> None:
    """The built app exposes its entry command under $out/bin."""
    assert (sample.out / "bin" / _SAMPLE_PACKAGE).is_file(), (
        f"{_SAMPLE_PACKAGE}: entry command at $out/bin/{_SAMPLE_PACKAGE}: missing"
    )


def test_sample_python_package_importable(sample: _Sample) -> None:
    """The built app's bundled tree carries its Python package."""
    short = _SAMPLE_PACKAGE.removeprefix("nucleus-")
    module = "nucleus_" + short.replace("-", "_")
    assert (sample.out / "src" / module / "__init__.py").is_file(), (
        f"{_SAMPLE_PACKAGE}: $out/src/{module} is importable: missing"
    )


def test_sample_bash_guard_present(sample: _Sample) -> None:
    """The bundled tree carries the shared bash guard."""
    assert (sample.out / "src/scripts/lib/bash-guard.sh").exists(), (
        f"{_SAMPLE_PACKAGE}: $out/src/scripts/lib/bash-guard.sh present: missing"
    )


def test_script_tree_has_no_whole_src_input(sample: _Sample) -> None:
    """The script tree derivation does not reference a whole-src input."""
    try:
        refs = _nix_store_references(sample.drv)
    except AssertionError as error:
        raise AssertionError(
            f"script tree derivation references are readable: {error}"
        ) from error
    whole = tuple(
        ref for ref in refs if re.search(r"/[0-9a-z]{32}-src$", ref) is not None
    )
    assert not whole, "script tree has no whole-src/ input: " + "\n".join(whole)


def test_script_tree_bundles_scripts_and_named_packages_only(sample: _Sample) -> None:
    """The script tree carries no hosts, modules, platforms, or unlisted packages."""
    bundled = "".join(
        f" src/{extra}"
        for extra in _FORBIDDEN_TREE_ENTRIES
        if (sample.tree / extra).exists()
    )
    assert not bundled, (
        f"script tree bundles scripts/ and the named packages only: present:{bundled}"
    )


@pytest.mark.parametrize("package", ("nucleus", "nucleus_gc"))
def test_sample_tree_carries_python_package(sample: _Sample, package: str) -> None:
    """The sample tree carries its own package and the shared nucleus package."""
    assert (sample.tree / package).exists(), (
        f"{_SAMPLE_PACKAGE} tree carries src/{package}: missing"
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


def test_sample_test_lib_uses_store_bash(sample: _Sample) -> None:
    """The named sample script starts with the pinned store bash shebang."""
    script = sample.out / "src/scripts/tests/test-lib.sh"
    assert script.is_file(), f"sample {script} uses store bash: missing"
    first = _first_line(script)
    assert re.fullmatch(r"#!/nix/store/.*-bash-.*/bin/bash", first), (
        f"sample {script} uses store bash: got: {first}"
    )


def test_registered_apps_were_read_from_flake(app_derivations: dict[str, str]) -> None:
    """The flake package listing yields at least one registered app."""
    assert app_derivations, (
        "registered apps were read from the flake: no nucleus-* package matched"
    )


def test_sample_and_utility_app_are_registered(app_derivations: dict[str, str]) -> None:
    """The sample app and the utility app are both registered."""
    assert "nucleus-gc" in app_derivations and "nucleus-utils" in app_derivations, (
        "the sample and the utility app are registered: "
        "nucleus-gc or nucleus-utils missing from the flake"
    )


def test_registered_apps_use_the_one_app_builder(
    app_derivations: dict[str, str],
) -> None:
    """Every registered app's derivation name matches writeNucleusShellApplication."""
    failures: list[str] = []
    for name, drv in app_derivations.items():
        short = name.removeprefix("nucleus-")
        expected = f"{short}-nucleus-app"
        basename = drv.rsplit("/", maxsplit=1)[-1]
        drv_name = basename.split("-", maxsplit=1)[1] if "-" in basename else basename
        drv_name = drv_name.removesuffix(".drv")
        if drv_name != expected:
            failures.append(
                f"{name}: built by writeNucleusShellApplication: "
                f"derivation is {drv_name}, not {expected}"
            )
    assert not failures, "\n".join(failures)


def test_registered_apps_link_one_shared_script_tree(
    app_derivations: dict[str, str],
) -> None:
    """Each registered app links exactly one shared script tree."""
    failures: list[str] = []
    for name, drv in app_derivations.items():
        try:
            trees = _script_trees(drv)
        except AssertionError as error:
            failures.append(f"{name}: links one shared script tree: {error}")
            continue
        if len(trees) != 1:
            found = "\n".join(trees) if trees else "none"
            failures.append(f"{name}: links one shared script tree: found: {found}")
    assert not failures, "\n".join(failures)


def test_registered_app_trees_carry_their_python_packages(
    app_derivations: dict[str, str],
) -> None:
    """Every registered app's script tree carries src/nucleus and its own module."""
    failures: list[str] = []
    for name, drv in app_derivations.items():
        try:
            trees = _script_trees(drv)
        except AssertionError as error:
            failures.append(f"{name}: links one shared script tree: {error}")
            continue
        if len(trees) != 1:
            continue
        tree = trees[0]
        try:
            refs = _nix_store_references(tree)
        except AssertionError as error:
            failures.append(f"{name}: tree references are readable: {error}")
            continue
        short = name.removeprefix("nucleus-")
        module = "nucleus_" + short.replace("-", "_")
        missing = ""
        for package in ("nucleus", module):
            pattern = re.compile(rf"/[0-9a-z]{{32}}-{re.escape(package)}$")
            if not any(pattern.search(ref) for ref in refs):
                missing += f" src/{package}"
        if missing:
            failures.append(
                f"{name}: tree carries src/nucleus and src/{module}: missing:{missing}"
            )
    assert not failures, "\n".join(failures)
