"""Contract tests over every ``Identity`` call and every ``label=`` literal under ``src/``."""

import ast
import re
from pathlib import Path

from nucleus.core import identity as identity_module

"""Public API of this test module (empty)."""
__all__ = ()

"""The repository root these tests scan."""
_REPO_ROOT = Path(__file__).resolve().parents[1]

"""The kebab-case grammar every identity id follows."""
_ID = re.compile(r"[a-z][a-z0-9]*(-[a-z0-9]+)*")

"""The module whose ``Identity`` import marks a call as an identity record."""
_IDENTITY_MODULE = "nucleus.core.identity"

"""The shared identity module, which defines the record instead of importing it."""
_IDENTITY_FILE = "src/nucleus/core/identity.py"

"""The identity ids the canonical audit retired as over-specific."""
_RETIRED_IDS = frozenset({"caddy-trust", "jellyfin-library"})

"""The display names the canonical audit retired in favour of one identity."""
_RETIRED_NAMES = frozenset({"caddy trust", "jellyfin library"})

"""The retired raw command label, which ended in a colon as a display prefix."""
_RETIRED_PREFIX = "post-activation-user-jobs:"

"""Command-level labels that name a tool, a command, or a table column, not an identity."""
_COMMAND_LABELS = frozenset(
    {
        "agents-config",
        "autostart",
        "bootstrap",
        "bun",
        "camilladsp-heartbeat",
        "cargo-binstall",
        "charge-limit",
        "cursor-config",
        "gui-env",
        "hermes-config",
        "id",
        "linux-builder",
        "managed-services",
        "menu-bar",
        "number",
        "opencode",
        "opencode-config",
        "pi-agent-config",
        "prek",
        "psgallery",
        "pssa",
        "run-nix",
        "rustup",
        "sudo",
        "superpowers",
        "svc-instances",
        "system-service",
        "tooling",
        "update",
        "uv",
        "vscode",
    }
)


def _source_modules() -> tuple[Path, ...]:
    """Return every Python module under ``src/`` in a stable order."""
    return tuple(sorted((_REPO_ROOT / "src").rglob("*.py")))


def _declares_identity(path: Path, tree: ast.Module) -> bool:
    """Return whether ``tree`` defines or imports the shared ``Identity`` record."""
    if path.relative_to(_REPO_ROOT).as_posix() == _IDENTITY_FILE:
        return True
    for node in ast.walk(tree):
        if not isinstance(node, ast.ImportFrom) or node.module != _IDENTITY_MODULE:
            continue
        if any(alias.name == "Identity" for alias in node.names):
            return True
    return False


def _identity_calls() -> tuple[tuple[str, str, str], ...]:
    """Return the path, id, and name of every ``Identity`` call with literal arguments."""
    found: list[tuple[str, str, str]] = []
    for path in _source_modules():
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        if not _declares_identity(path, tree):
            continue
        relative = path.relative_to(_REPO_ROOT).as_posix()
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Name):
                continue
            if node.func.id != "Identity" or len(node.args) != 2:
                continue
            id_node, name_node = node.args
            if not (
                isinstance(id_node, ast.Constant)
                and isinstance(id_node.value, str)
                and isinstance(name_node, ast.Constant)
                and isinstance(name_node.value, str)
            ):
                continue
            found.append((relative, id_node.value, name_node.value))
    return tuple(found)


def _label_literals() -> tuple[tuple[str, str], ...]:
    """Return the path and value of every non-empty ``label=`` string literal under ``src/``."""
    found: list[tuple[str, str]] = []
    for path in _source_modules():
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        relative = path.relative_to(_REPO_ROOT).as_posix()
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            for keyword in node.keywords:
                if keyword.arg != "label":
                    continue
                if not isinstance(keyword.value, ast.Constant):
                    continue
                if not isinstance(keyword.value.value, str):
                    continue
                if keyword.value.value == "":
                    continue
                found.append((relative, keyword.value.value))
    return tuple(found)


def _identity_names() -> frozenset[str]:
    """Return every displayed identity name the literal ``Identity`` calls declare."""
    return frozenset(name for _path, _id, name in _identity_calls())


def test_every_identity_id_is_kebab_case_and_only_as_specific_as_its_concept() -> None:
    """Every literal ``Identity`` call carries a kebab id and a valid display name."""
    calls = _identity_calls()
    assert calls, "no Identity call was found under src/"
    for path, id_value, name_value in calls:
        assert _ID.fullmatch(id_value) is not None, f"{path}: id {id_value!r}"
        assert id_value not in _RETIRED_IDS, f"{path}: retired id {id_value!r}"
        assert name_value not in _RETIRED_NAMES, f"{path}: retired name {name_value!r}"
        assert ":" not in name_value, f"{path}: colon in name {name_value!r}"
        identity_module.validate_name(name_value)
        assert identity_module.Identity(id_value, name_value).name == name_value


def test_one_canonical_identity_exists_for_each_concept() -> None:
    """No two ids share a display name and no id carries two display names."""
    calls = _identity_calls()
    ids_by_name: dict[str, set[str]] = {}
    names_by_id: dict[str, set[str]] = {}
    for _path, id_value, name_value in calls:
        ids_by_name.setdefault(name_value, set()).add(id_value)
        names_by_id.setdefault(id_value, set()).add(name_value)
    duplicates = {name: ids for name, ids in ids_by_name.items() if len(ids) > 1}
    aliases = {
        id_value: names for id_value, names in names_by_id.items() if len(names) > 1
    }
    assert duplicates == {}, f"one display name with several ids: {duplicates}"
    assert aliases == {}, f"one id with several display names: {aliases}"


def test_every_label_literal_is_an_identity_name_or_an_allowlisted_command_label() -> (
    None
):
    """Every ``label=`` literal names an existing identity or a command-level allowlisted label."""
    names = _identity_names()
    for path, value in _label_literals():
        assert value in names or value in _COMMAND_LABELS, f"{path}: label {value!r}"


def test_no_retired_display_label_remains() -> None:
    """No ``label=`` literal and no identity keeps a retired or prefixed display spelling."""
    for path, value in _label_literals():
        assert value not in _RETIRED_NAMES, f"{path}: retired label {value!r}"
        assert value not in _RETIRED_IDS, f"{path}: retired label {value!r}"
        assert not value.startswith(_RETIRED_PREFIX), (
            f"{path}: prefixed label {value!r}"
        )
    for path, _id_value, name_value in _identity_calls():
        assert name_value not in _RETIRED_NAMES, f"{path}: retired name {name_value!r}"
        assert not name_value.startswith(_RETIRED_PREFIX), (
            f"{path}: prefixed name {name_value!r}"
        )
