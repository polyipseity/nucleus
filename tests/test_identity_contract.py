"""Contract tests over every ``Identity`` call and every displayed label under ``src/``."""

import ast
import re
from collections.abc import Mapping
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

"""The module that writes the console lines a command label prefixes."""
_OUTPUT_MODULE = "nucleus.core.output"

"""The module-level constant a console module fixes its command label in."""
_PROGRAM_CONSTANT = "_PROGRAM"

"""The identity ids the canonical audit retired as over-specific."""
_RETIRED_IDS = frozenset({"caddy-trust", "jellyfin-library"})

"""The display names the canonical audit retired in favour of one identity."""
_RETIRED_NAMES = frozenset({"caddy trust", "jellyfin library"})

"""The retired raw command label, which ended in a colon as a display prefix."""
_RETIRED_PREFIX = "post-activation-user-jobs:"

"""Command-level labels that name a tool, a command, or a table column, not an identity."""
_COMMAND_LABELS = frozenset(
    {
        "Cursor extensions",
        "PowerShell module setup",
        "VS Code config",
        "agents-config",
        "archiving-stack",
        "autostart",
        "bootstrap",
        "bun",
        "bun-setup",
        "camilladsp-autoconfig",
        "camilladsp-heartbeat",
        "camilladsp-setup",
        "cargo-binstall",
        "cargo-binstall-setup",
        "charge-limit",
        "clawhub-skills",
        "cloud",
        "cloud-drives",
        "completions",
        "config",
        "copy-to-clipboard",
        "cursor-config",
        "cursor-extensions",
        "dev-repos",
        "diagnostics",
        "dsc",
        "duperemove",
        "enable",
        "env",
        "gate",
        "generations",
        "git-ssh",
        "gui-env",
        "harness",
        "hermes-backup",
        "hermes-bridge",
        "hermes-config",
        "hermes-restore",
        "history",
        "id",
        "input-language",
        "install-pwsh-module",
        "integrations",
        "launch-nvim",
        "linux-builder",
        "litellm",
        "litellm-daemon",
        "macos",
        "macos-configure-input-config",
        "macos-generate-sf-symbols",
        "managed-services",
        "menu-bar",
        "merge-qtpass",
        "nix-index",
        "notify",
        "ntfs-3g",
        "nucleus",
        "nucleus hub",
        "number",
        "opencode",
        "opencode-config",
        "optimize-pdf",
        "packages",
        "pi",
        "pi-agent-config",
        "prek",
        "provision-wallpaper",
        "psgallery",
        "pssa",
        "qtpass",
        "rclone-mount",
        "rdp",
        "repo",
        "resolve-user-homedir",
        "rosetta",
        "run-nix",
        "rustup",
        "rv-packages",
        "safe-delete shims",
        "scheduled-tasks",
        "scoop",
        "secret decryption",
        "secrets",
        "source build",
        "store",
        "strip-metadata",
        "sudo",
        "suggestions",
        "superpowers",
        "svc-instances",
        "symlinks",
        "system services",
        "system-service",
        "system-services",
        "tooling",
        "tree",
        "update",
        "user-secrets",
        "uv",
        "vagrant",
        "verification",
        "vscode",
        "vscode-config",
        "vscode-extensions",
        "windows-system",
    }
)


def _source_modules() -> tuple[Path, ...]:
    """Return every Python module under ``src/`` in a stable order."""
    return tuple(sorted((_REPO_ROOT / "src").rglob("*.py")))


def _module_tree(path: Path) -> ast.Module:
    """Return the parsed syntax tree of ``path``."""
    return ast.parse(path.read_text(encoding="utf-8"), filename=str(path))


def _declares_identity(path: Path, tree: ast.Module) -> bool:
    """Return whether ``tree`` defines, imports, or names the shared ``Identity`` record."""
    if path.relative_to(_REPO_ROOT).as_posix() == _IDENTITY_FILE:
        return True
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.ImportFrom)
            and node.module == _IDENTITY_MODULE
            and any(alias.name == "Identity" for alias in node.names)
        ):
            return True
        if (
            isinstance(node, ast.ImportFrom)
            and node.module == "nucleus.core"
            and any(alias.name == "identity" for alias in node.names)
        ):
            return True
        if isinstance(node, ast.Import) and any(
            alias.name == _IDENTITY_MODULE for alias in node.names
        ):
            return True
    return False


def _emits_console(tree: ast.Module) -> bool:
    """Return whether ``tree`` writes its lines through :mod:`nucleus.core.output`."""
    for node in ast.walk(tree):
        if not isinstance(node, ast.ImportFrom):
            continue
        if node.module not in {"nucleus.core", _OUTPUT_MODULE}:
            continue
        if any(alias.name == "output" for alias in node.names):
            return True
    return False


def _string_constants(tree: ast.Module) -> dict[str, str]:
    """Return every module-level name a plain string literal is assigned to."""
    constants: dict[str, str] = {}
    for node in tree.body:
        if isinstance(node, ast.Assign):
            targets, value = node.targets, node.value
        elif isinstance(node, ast.AnnAssign):
            targets, value = [node.target], node.value
        else:
            continue
        if not isinstance(value, ast.Constant) or not isinstance(value.value, str):
            continue
        for target in targets:
            if isinstance(target, ast.Name):
                constants[target.id] = value.value
    return constants


def _identity_arguments(node: ast.AST) -> tuple[str, str] | None:
    """Return the literal id and name of one ``Identity`` call, mixed forms included.

    Positional ``Identity(id, name)``, keyword ``Identity(id=..., name=...)``,
    mixed ``Identity(id, name=...)``, and attribute ``identity.Identity(...)``
    calls are read; anything else answers ``None``.
    """
    if not isinstance(node, ast.Call):
        return None
    if isinstance(node.func, ast.Name):
        if node.func.id != "Identity":
            return None
    elif isinstance(node.func, ast.Attribute):
        if node.func.attr != "Identity":
            return None
    else:
        return None
    keywords = {keyword.arg: keyword.value for keyword in node.keywords}
    id_node = node.args[0] if node.args else keywords.get("id")
    name_node = node.args[1] if len(node.args) > 1 else keywords.get("name")
    if not (
        isinstance(id_node, ast.Constant)
        and isinstance(id_node.value, str)
        and isinstance(name_node, ast.Constant)
        and isinstance(name_node.value, str)
    ):
        return None
    return id_node.value, name_node.value


def _identity_calls() -> tuple[tuple[str, str, str], ...]:
    """Return the path, id, and name of every ``Identity`` call with literal arguments."""
    found: list[tuple[str, str, str]] = []
    for path in _source_modules():
        tree = _module_tree(path)
        if not _declares_identity(path, tree):
            continue
        relative = path.relative_to(_REPO_ROOT).as_posix()
        for node in ast.walk(tree):
            arguments = _identity_arguments(node)
            if arguments is None:
                continue
            found.append((relative, *arguments))
    return tuple(found)


def _identity_variables() -> dict[str, str]:
    """Return the display name of every module-level name bound to an ``Identity``."""
    found: dict[str, str] = {}
    for path in _source_modules():
        tree = _module_tree(path)
        if not _declares_identity(path, tree):
            continue
        for node in tree.body:
            if isinstance(node, ast.Assign):
                targets, value = node.targets, node.value
            elif isinstance(node, ast.AnnAssign) and node.value is not None:
                targets, value = [node.target], node.value
            else:
                continue
            arguments = _identity_arguments(value)
            if arguments is None:
                continue
            for target in targets:
                if isinstance(target, ast.Name):
                    found[target.id] = arguments[1]
    return found


def _emit_command(node: ast.Call, identity_variables: Mapping[str, str]) -> str | None:
    """Return the label an ``output.emit`` call passes as its first positional argument.

    A non-empty string literal and the ``.name`` of a module-level ``Identity``
    are read; a parameter, variable, or computed expression is not a label here.
    """
    if not (
        isinstance(node.func, ast.Attribute)
        and node.func.attr == "emit"
        and isinstance(node.func.value, ast.Name)
        and node.func.value.id == "output"
        and node.args
    ):
        return None
    first = node.args[0]
    if isinstance(first, ast.Constant) and isinstance(first.value, str):
        return first.value or None
    if (
        isinstance(first, ast.Attribute)
        and first.attr == "name"
        and isinstance(first.value, ast.Name)
    ):
        return identity_variables.get(first.value.id)
    return None


def _module_labels(
    tree: ast.Module, *, emits_console: bool, identity_variables: Mapping[str, str]
) -> tuple[str, ...]:
    """Return the displayed label values one module declares.

    A label is a non-empty ``label=`` string literal, a ``label=`` name that
    resolves to a module-level string constant, the first positional argument of
    an ``output.emit`` call when it is a literal or an identity's ``.name``, or
    the ``_PROGRAM`` constant of a module that writes console lines itself.
    """
    found: list[str] = []
    constants = _string_constants(tree)
    if emits_console and _PROGRAM_CONSTANT in constants:
        found.append(constants[_PROGRAM_CONSTANT])
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        command = _emit_command(node, identity_variables)
        if command is not None:
            found.append(command)
        for keyword in node.keywords:
            if keyword.arg != "label":
                continue
            value = keyword.value
            if isinstance(value, ast.Constant) and isinstance(value.value, str):
                if value.value != "":
                    found.append(value.value)
            elif isinstance(value, ast.Name) and value.id in constants:
                found.append(constants[value.id])
    return tuple(found)


def _displayed_labels() -> tuple[tuple[str, str], ...]:
    """Return the path and value of every displayed label under ``src/``."""
    found: list[tuple[str, str]] = []
    identity_variables = _identity_variables()
    for path in _source_modules():
        tree = _module_tree(path)
        relative = path.relative_to(_REPO_ROOT).as_posix()
        labels = _module_labels(
            tree,
            emits_console=_emits_console(tree),
            identity_variables=identity_variables,
        )
        found.extend((relative, value) for value in labels)
    return tuple(found)


def _identity_names() -> frozenset[str]:
    """Return every displayed identity name the literal ``Identity`` calls declare."""
    return frozenset(name for _path, _id, name in _identity_calls())


def test_the_label_scan_reads_inline_literals_and_assigned_constants() -> None:
    """A ``label=`` literal, an assigned constant, ``_PROGRAM``, and ``emit`` are read."""
    tree = ast.parse(
        '"""A synthetic console module."""\n'
        '_LABEL = "synthetic"\n'
        '_PROGRAM = "synthetic-program"\n'
        "def run(call, child, output):\n"
        '    call(label="inline")\n'
        "    child(label=_LABEL)\n"
        '    output.emit("emitted", "message")\n'
        '    output.emit(SOUP.name, "message")\n'
    )
    variables = {"SOUP": "soup"}
    assert sorted(
        _module_labels(tree, emits_console=False, identity_variables=variables)
    ) == ["emitted", "inline", "soup", "synthetic"]
    assert sorted(
        _module_labels(tree, emits_console=True, identity_variables=variables)
    ) == ["emitted", "inline", "soup", "synthetic", "synthetic-program"]


def test_the_identity_scan_reads_positional_keyword_and_mixed_calls() -> None:
    """Positional, keyword, mixed, and attribute ``Identity`` calls are all read."""
    calls = [
        node
        for node in ast.walk(
            ast.parse(
                'Identity("one", "One")\n'
                'Identity(id="two", name="Two")\n'
                'Identity("three", name="Three")\n'
                'identity.Identity(id="four", name="Four")\n'
                'Identity("five")\n'
            )
        )
        if isinstance(node, ast.Call)
    ]
    assert [_identity_arguments(node) for node in calls] == [
        ("one", "One"),
        ("two", "Two"),
        ("three", "Three"),
        ("four", "Four"),
        None,
    ]
    variables = _identity_variables()
    assert variables, "no Identity variable was found under src/"
    for path, _id_value, name_value in _identity_calls():
        assert name_value in variables.values(), f"{path}: unread name {name_value!r}"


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
    """No concept is defined twice, no two ids share a name, and no id carries two names."""
    calls = _identity_calls()
    assert calls, "no Identity call was found under src/"
    definitions: dict[tuple[str, str], list[str]] = {}
    ids_by_name: dict[str, set[str]] = {}
    names_by_id: dict[str, set[str]] = {}
    for path, id_value, name_value in calls:
        definitions.setdefault((id_value, name_value), []).append(path)
        ids_by_name.setdefault(name_value, set()).add(id_value)
        names_by_id.setdefault(id_value, set()).add(name_value)
    repeated = {pair: paths for pair, paths in definitions.items() if len(paths) > 1}
    duplicates = {name: ids for name, ids in ids_by_name.items() if len(ids) > 1}
    aliases = {
        id_value: names for id_value, names in names_by_id.items() if len(names) > 1
    }
    assert repeated == {}, f"one concept defined more than once: {repeated}"
    assert duplicates == {}, f"one display name with several ids: {duplicates}"
    assert aliases == {}, f"one id with several display names: {aliases}"


def test_every_displayed_label_is_an_identity_name_or_an_allowlisted_command_label() -> (
    None
):
    """Every displayed label names an existing identity or an allowlisted command label."""
    names = _identity_names()
    assert names, "no Identity name was found under src/"
    labels = _displayed_labels()
    assert labels, "no displayed label was found under src/"
    for path, value in labels:
        assert value in names or value in _COMMAND_LABELS, f"{path}: label {value!r}"


def test_no_retired_display_label_remains() -> None:
    """No displayed label and no identity keeps a retired or prefixed display spelling."""
    labels = _displayed_labels()
    assert labels, "no displayed label was found under src/"
    for path, value in labels:
        assert value not in _RETIRED_NAMES, f"{path}: retired label {value!r}"
        assert value not in _RETIRED_IDS, f"{path}: retired label {value!r}"
        assert not value.startswith(_RETIRED_PREFIX), (
            f"{path}: prefixed label {value!r}"
        )
    calls = _identity_calls()
    assert calls, "no Identity call was found under src/"
    for path, _id_value, name_value in calls:
        assert name_value not in _RETIRED_NAMES, f"{path}: retired name {name_value!r}"
        assert not name_value.startswith(_RETIRED_PREFIX), (
            f"{path}: prefixed name {name_value!r}"
        )
