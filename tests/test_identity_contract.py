"""Contract tests over every ``Identity`` call and every displayed label under ``src/``."""

import ast
import re
from collections.abc import Mapping
from dataclasses import dataclass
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
        "automator-workflows",
        "autostart",
        "bootstrap",
        "bun",
        "bun-setup",
        "camilladsp-autoconfig",
        "camilladsp-heartbeat",
        "camilladsp-setup",
        "caps-lock",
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
        "display",
        "dsc",
        "duperemove",
        "enable",
        "env",
        "gate",
        "generations",
        "gimp",
        "git-ssh",
        "gui-env",
        "harness",
        "hermes-backup",
        "hermes-bridge",
        "hermes-config",
        "hermes-restore",
        "history",
        "iCloud",
        "id",
        "input-language",
        "install-pwsh-module",
        "integrations",
        "launch-nvim",
        "linux-builder",
        "litellm",
        "litellm-daemon",
        "macos",
        "macos-configure-finder-sidebar",
        "macos-configure-input-config",
        "macos-configure-preflight-privacy",
        "macos-generate-sf-symbols",
        "macos-purge-preferences",
        "macos-set-gui-env",
        "managed-services",
        "menu-bar",
        "merge-qtpass",
        "nightlight",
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
        "power",
        "prek",
        "provision-wallpaper",
        "psgallery",
        "PSSA",
        "qtpass",
        "rclone-mount",
        "rdp",
        "repo",
        "resolve-user-homedir",
        "rosetta",
        "run Nix",
        "rustup",
        "rv-packages",
        "safe-delete shims",
        "scheduled-tasks",
        "scoop",
        "secret decryption",
        "secrets",
        "source build",
        "spotlight",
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


@dataclass(frozen=True, slots=True)
class _StageModule:
    """One parsed module's import aliases and top-level assignments."""

    tree: ast.Module
    imports: Mapping[str, tuple[str, str, str]]
    assignments: Mapping[str, ast.expr]


def _stage_modules(sources: Mapping[str, str]) -> dict[str, _StageModule]:
    """Return the import and assignment view of every source module."""
    modules: dict[str, _StageModule] = {}
    for relative, text in sorted(sources.items()):
        tree = ast.parse(text, filename=relative)
        imports: dict[str, tuple[str, str, str]] = {}
        assignments: dict[str, ast.expr] = {}
        for node in tree.body:
            if isinstance(node, ast.ImportFrom):
                module_path = (
                    _imported_module(node.module, sources)
                    if node.module is not None
                    else None
                )
                if node.level or module_path is None:
                    continue
                for alias in node.names:
                    if alias.name == "*":
                        continue
                    local = alias.asname or alias.name
                    submodule = _imported_module(f"{node.module}.{alias.name}", sources)
                    if submodule is not None:
                        imports[local] = ("module", submodule, "")
                    else:
                        imports[local] = ("symbol", module_path, alias.name)
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.asname is None:
                        continue
                    module_path = _imported_module(alias.name, sources)
                    if module_path is not None:
                        imports[alias.asname] = ("module", module_path, "")
            elif isinstance(node, ast.Assign):
                for target in node.targets:
                    if isinstance(target, ast.Name):
                        assignments[target.id] = node.value
            elif (
                isinstance(node, ast.AnnAssign)
                and node.value is not None
                and isinstance(node.target, ast.Name)
            ):
                assignments[node.target.id] = node.value
        modules[relative] = _StageModule(tree, imports, assignments)
    return modules


def _imported_module(dotted: str, sources: Mapping[str, str]) -> str | None:
    """Return the source path a dotted module name resolves to, if present."""
    stem = dotted.replace(".", "/")
    for candidate in (f"src/{stem}.py", f"src/{stem}/__init__.py"):
        if candidate in sources:
            return candidate
    return None


def _identity_from_binding(
    module: str,
    name: str,
    modules: Mapping[str, _StageModule],
    seen: frozenset[tuple[str, str]],
) -> tuple[str, str] | None:
    """Return the literal id and name a module binding carries, following aliases."""
    key = (module, name)
    if key in seen:
        return None
    data = modules.get(module)
    if data is None:
        return None
    next_seen = seen | {key}
    if name in data.assignments:
        return _identity_from_expression(
            data.assignments[name], module, modules, next_seen, allow_call=True
        )
    imported = data.imports.get(name)
    if imported is None or imported[0] != "symbol":
        return None
    return _identity_from_binding(imported[1], imported[2], modules, next_seen)


def _identity_from_expression(
    expression: ast.expr,
    module: str,
    modules: Mapping[str, _StageModule],
    seen: frozenset[tuple[str, str]],
    *,
    allow_call: bool,
) -> tuple[str, str] | None:
    """Return the canonical identity record an expression names, if it names one."""
    if allow_call:
        arguments = _identity_arguments(expression)
        if arguments is not None:
            return arguments
    if isinstance(expression, ast.Name):
        return _identity_from_binding(module, expression.id, modules, seen)
    if isinstance(expression, ast.Attribute) and isinstance(expression.value, ast.Name):
        imported = modules[module].imports.get(expression.value.id)
        if imported is not None and imported[0] == "module":
            return _identity_from_binding(imported[1], expression.attr, modules, seen)
    return None


def _is_identity_call(node: ast.AST) -> bool:
    """Return whether ``node`` calls the shared ``Identity`` constructor."""
    if not isinstance(node, ast.Call):
        return False
    if isinstance(node.func, ast.Name):
        return node.func.id == "Identity"
    return isinstance(node.func, ast.Attribute) and node.func.attr == "Identity"


def _is_named_call(node: ast.AST, name: str) -> bool:
    """Return whether ``node`` calls ``name`` as a name or module attribute."""
    if not isinstance(node, ast.Call):
        return False
    if isinstance(node.func, ast.Name):
        return node.func.id == name
    return isinstance(node.func, ast.Attribute) and node.func.attr == name


def _identity_argument(node: ast.Call) -> ast.expr | None:
    """Return a frame or step call's identity argument, positional or keyword."""
    if node.args:
        return node.args[0]
    for keyword in node.keywords:
        if keyword.arg == "identity":
            return keyword.value
    return None


def _is_frame_call(node: ast.AST, imports: Mapping[str, tuple[str, str, str]]) -> bool:
    """Return whether ``node`` opens a phase or step frame from apply or GC."""
    if not isinstance(node, ast.Call):
        return False
    if isinstance(node.func, ast.Attribute) and isinstance(node.func.value, ast.Name):
        imported = imports.get(node.func.value.id)
        if imported is None or imported[0] != "module":
            return False
        target, name = imported[1], node.func.attr
    elif isinstance(node.func, ast.Name):
        imported = imports.get(node.func.id)
        if imported is None or imported[0] != "symbol":
            return False
        target, name = imported[1], imported[2]
    else:
        return False
    return (target == "src/nucleus/core/frames.py" and name in {"Phase", "Step"}) or (
        target == "src/nucleus_gc/console.py" and name == "step"
    )


def _is_roster_field_expression(expression: ast.expr) -> bool:
    """Return whether ``expression`` reads a roster object's ``identity`` field."""
    return (
        isinstance(expression, ast.Attribute)
        and expression.attr == "identity"
        and isinstance(expression.value, ast.Name)
    )


def _stage_identity_scan(sources: Mapping[str, str]) -> tuple[tuple[str, ...], int]:
    """Return offenders and checked count for canonical phase and step identities."""
    modules = _stage_modules(sources)
    offenders: list[str] = []
    checked = 0
    for relative, data in modules.items():
        if relative in {"src/nucleus_apply/stages.py", "src/nucleus_gc/steps.py"}:
            for name, value in data.assignments.items():
                if _is_identity_call(value) and _identity_arguments(value) is None:
                    offenders.append(
                        f"{relative}:{value.lineno}: module-level {name} builds an Identity"
                        " without isolated literal id and display name"
                    )
        for node in ast.walk(data.tree):
            if _is_named_call(node, "GcStep"):
                assert isinstance(node, ast.Call)
                argument = _identity_argument(node)
                resolved = (
                    _identity_from_expression(
                        argument, relative, modules, frozenset(), allow_call=False
                    )
                    if argument is not None
                    else None
                )
                if resolved is None:
                    offenders.append(
                        f"{relative}:{node.lineno}: GcStep identity is not a canonical"
                        " module-level Identity record with a literal display name"
                    )
                else:
                    checked += 1
        has_gc_step = any(
            _is_named_call(node, "GcStep") for node in ast.walk(data.tree)
        )
        for node in ast.walk(data.tree):
            if not _is_frame_call(node, data.imports):
                continue
            assert isinstance(node, ast.Call)
            argument = _identity_argument(node)
            if argument is None:
                offenders.append(
                    f"{relative}:{node.lineno}: frame call has no identity"
                )
                continue
            if _is_roster_field_expression(argument):
                if not has_gc_step:
                    offenders.append(
                        f"{relative}:{node.lineno}: roster identity field has no GcStep"
                    )
                else:
                    checked += 1
                continue
            resolved = _identity_from_expression(
                argument, relative, modules, frozenset(), allow_call=False
            )
            if resolved is None:
                offenders.append(
                    f"{relative}:{node.lineno}: frame identity {ast.unparse(argument)}"
                    " is not a canonical module-level Identity record with a literal"
                    " display name"
                )
            else:
                checked += 1
    stages = modules.get("src/nucleus_apply/stages.py")
    if stages is None:
        offenders.append("src/nucleus_apply/stages.py: missing phase roster module")
    else:
        for roster in ("APPLY_PHASES", "HEALTH_PHASES", "APPLY_STEPS"):
            value = stages.assignments.get(roster)
            if not isinstance(value, ast.Tuple):
                offenders.append(
                    f"src/nucleus_apply/stages.py: {roster} is not a literal tuple"
                )
                continue
            for element in value.elts:
                resolved = _identity_from_expression(
                    element,
                    "src/nucleus_apply/stages.py",
                    modules,
                    frozenset(),
                    allow_call=False,
                )
                if resolved is None:
                    offenders.append(
                        f"src/nucleus_apply/stages.py:{value.lineno}: {roster} element"
                        f" {ast.unparse(element)} is not a canonical module-level Identity"
                        " record with a literal display name"
                    )
                else:
                    checked += 1
    return tuple(offenders), checked


def test_every_phase_and_step_identity_has_a_default_name_source() -> None:
    """Every apply phase and step identity resolves to one canonical literal record."""
    sources = {
        path.relative_to(_REPO_ROOT).as_posix(): path.read_text(encoding="utf-8")
        for path in _source_modules()
    }
    offenders, checked = _stage_identity_scan(sources)
    assert checked > 0, "stage identity scan checked no phase or step identities"
    assert offenders == (), "\n".join(offenders)


def test_the_stage_identity_scan_rejects_an_inline_or_nonliteral_identity() -> None:
    """An inline frame identity and a nonliteral module Identity are both offenders."""
    sources = {
        "src/nucleus/core/__init__.py": "",
        "src/nucleus/core/frames.py": "",
        "src/nucleus_apply/__init__.py": "",
        "src/nucleus_apply/stages.py": (
            "from nucleus.core.identity import Identity\n"
            'PHASE = Identity("phase", "phase")\n'
            "BROKEN = Identity(name, name)\n"
            "APPLY_PHASES = (PHASE,)\n"
            "HEALTH_PHASES = (PHASE,)\n"
            "APPLY_STEPS = (PHASE,)\n"
        ),
        "src/nucleus_apply/use.py": (
            "from nucleus.core import frames\n"
            "from nucleus_apply import stages\n"
            "def run(progress):\n"
            '    frames.Step(Identity("new-step", "new step"), progress)\n'
            "    frames.Step(stages.PHASE, progress)\n"
        ),
    }
    offenders, checked = _stage_identity_scan(sources)
    assert checked >= 1
    assert len(offenders) == 2, offenders
    assert any(
        "use.py:4" in offender and "new-step" in offender for offender in offenders
    )
    assert any(
        "stages.py:3" in offender and "BROKEN" in offender for offender in offenders
    )
