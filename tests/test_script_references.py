"""Every repository path a command builds or a runner names is a file that is there.

A path that outlived its target does not break the checkout build; only the host
that runs the step finds out, because these paths execute before any dependency
exists and nothing else reaches them.
The corpus is every module under ``src/`` and ``scripts/``, and a tail resolves
from the repository root or from an ancestor of the module that builds it, which
is where ``Path(__file__).resolve().parents[N]`` lands. A path a constructor
builds from a literal, whether ``Path("src/nucleus_integrations") / "apps.json"`` or
``Path("src/nucleus_integrations/apps.json")``, is a repository path too. One that begins at a
home-relative module constant is not, however its later segments read.

Two more references are written as text rather than built, so no constructor can
carry them and the scan above never saw them: a workflow command line and a
``prek.toml`` hook entry. Both resolve from the checkout root and name a script
that only the host running it reaches, so a stale name breaks a runner rather
than the checkout build. A workflow ``with.configFile`` value is a third text
reference, resolved the same way from the checkout root. The tokens below are
read from those files, and existence at the checkout root is the whole rule.
"""

import ast
import re
from collections.abc import Mapping
from pathlib import Path
from typing import cast

import yaml

"""Public API of this test module (empty)."""
__all__ = ()

"""The repository root, from this file's location."""
_REPO_ROOT = Path(__file__).resolve().parents[1]

"""The trees whose built paths a command executes."""
_CORPUS = (_REPO_ROOT / "src", _REPO_ROOT / "scripts")

"""The repository directories a built path has to resolve under."""
_REPOSITORY_ROOTS = ("scripts", "src", "tests")

"""The prefixes one of those directories gives a built path's tail."""
_REPOSITORY_PREFIXES = tuple(f"{root}/" for root in _REPOSITORY_ROOTS)

"""The constructors that build an absolute or relative tree from literal parts."""
_PATH_CONSTRUCTORS = ("Path", "PurePath", "PurePosixPath", "PureWindowsPath")

"""The workflows whose command lines a runner executes."""
_WORKFLOWS = _REPO_ROOT / ".github" / "workflows"

"""The hook configuration that names the command each local hook runs."""
_HOOK_CONFIG = _REPO_ROOT / "prek.toml"

"""The top-level trees a command line or a hook entry can name from the checkout root."""
_NAMED_ROOTS = (".agents", ".github", "scripts", "src", "tests")

"""The prefixes those trees give a named path's tail."""
_NAMED_PREFIXES = tuple(f"{root}/" for root in _NAMED_ROOTS)

"""A GitHub expression, whose contents are an expression and not a literal path."""
_EXPRESSION = re.compile(r"\$\{\{.*?\}\}", re.DOTALL)

"""A path named as one token or after ``=``, as a command line or hook entry spells it."""
_NAMED_PATH = re.compile(
    rf"(?:^|[\s=])(?P<path>(?:{'|'.join(map(re.escape, _NAMED_ROOTS))})/[^\s'\"]+)"
)

"""A path named from the checkout root, so the leading ``./`` has to come off first."""
_DOT_SLASH_PATH = re.compile(r"(?:^|\s)(?P<path>\./[^\s'\"]+)")


def _joined_constants(node: ast.AST) -> tuple[list[str], ast.AST]:
    """Return one ``/`` join's constants and the expression they extend.

    Every literal a path constructor takes is one of those constants, because
    ``Path("src") / "lockfiles"``, ``Path("src", "lockfiles")``, and
    ``Path("src/lockfiles")`` name the same tree as ``root / "src" / "lockfiles"``,
    and the earlier guard skipped the first two.
    """
    parts: list[str] = []
    current = node
    while isinstance(current, ast.BinOp) and isinstance(current.op, ast.Div):
        right = current.right
        if not (isinstance(right, ast.Constant) and isinstance(right.value, str)):
            break
        parts.append(right.value)
        current = current.left
    parts.reverse()
    leading = _constructor_parts(current)
    return ([*leading, *parts] if leading is not None else parts), current


def _constructor_parts(node: ast.AST) -> list[str] | None:
    """Return every literal component a path constructor builds from."""
    if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Name):
        return None
    if node.func.id not in _PATH_CONSTRUCTORS or not node.args:
        return None
    parts: list[str] = []
    for argument in node.args:
        if not isinstance(argument, ast.Constant) or not isinstance(
            argument.value, str
        ):
            return None
        parts.append(argument.value)
    return parts


def _module_constants(tree: ast.Module) -> dict[str, ast.expr]:
    """Return every module-level name's assigned expression."""
    constants: dict[str, ast.expr] = {}
    for statement in tree.body:
        if isinstance(statement, ast.Assign):
            for target in statement.targets:
                if isinstance(target, ast.Name):
                    constants[target.id] = statement.value
        elif (
            isinstance(statement, ast.AnnAssign)
            and isinstance(statement.target, ast.Name)
            and statement.value is not None
        ):
            constants[statement.target.id] = statement.value
    return constants


def _repository_relative(root: ast.AST, constants: Mapping[str, ast.expr]) -> bool:
    """Return whether the join ``root`` begins inside the repository.

    A join that begins at a module constant is resolved through it, because
    ``_EXTENSION = Path(".pi", ...)`` is a home-relative tree whose later
    segments happen to spell ``src/...``. A name with no module-level assignment
    is a parameter or a loop variable, which these call sites bind to the
    checkout or to a directory inside it. A constructor's first literal names
    the tree it builds from, whether it holds one component or several.
    """
    match root:
        case ast.Name(id=name):
            value = constants.get(name)
            return True if value is None else _repository_relative(value, constants)
        case ast.BinOp(op=ast.Div(), left=left):
            return _repository_relative(left, constants)
        case ast.Call():
            parts = _constructor_parts(root)
            return (
                True
                if parts is None
                else parts[0].split("/", maxsplit=1)[0] in _REPOSITORY_ROOTS
            )
        case _:
            return True


def _bases(source: Path) -> tuple[Path, ...]:
    """Return every directory inside the repository that ``source`` can join from."""
    bases: list[Path] = []
    for candidate in (source.parent, *source.parents):
        if not candidate.is_relative_to(_REPO_ROOT):
            break
        bases.append(candidate)
    return tuple(bases)


def _named_paths(text: str) -> set[str]:
    """Return every repository path a command line or a hook entry names.

    A GitHub expression is dropped first, because its contents are an expression
    rather than a path. A ``./`` reference is a path spelled from the checkout
    root, so ``./src#nucleus`` is deliberately not one: the ``#`` names a flake
    attribute, not a file, and no existence check applies to it. A token that
    still carries a ``$`` is a variable this text cannot resolve, and the scan
    leaves it alone rather than guessing what it expands to.
    """
    commands = _EXPRESSION.sub("", text)
    named: set[str] = set()
    for pattern in (_NAMED_PATH, _DOT_SLASH_PATH):
        for match in pattern.finditer(commands):
            path = match.group("path").removeprefix("./")
            if "$" in path or not path.startswith(_NAMED_PREFIXES):
                continue
            named.add(path)
    return named


def _unresolved(source: Path) -> tuple[set[str], set[str]]:
    """Return the paths one entry-point file names and the ones that are absent."""
    named = _named_paths(source.read_text(encoding="utf-8"))
    missing = {
        f"{source.relative_to(_REPO_ROOT)}: {path}"
        for path in named
        if not (_REPO_ROOT / path).exists()
    }
    return named, missing


def test_every_repository_path_a_command_builds_exists() -> None:
    """A built path under ``scripts/`` or ``src/`` names a real entry."""
    missing: set[str] = set()
    for source in sorted(path for tree in _CORPUS for path in tree.rglob("*.py")):
        tree = ast.parse(source.read_text(encoding="utf-8"), filename=str(source))
        constants = _module_constants(tree)
        bases = _bases(source)
        for node in ast.walk(tree):
            parts, root = _joined_constants(node)
            relative = "/".join(parts)
            if relative not in _REPOSITORY_ROOTS and not relative.startswith(
                _REPOSITORY_PREFIXES
            ):
                continue
            if not _repository_relative(root, constants):
                continue
            if not any((base / relative).exists() for base in bases):
                missing.add(f"{source.relative_to(_REPO_ROOT)}: {relative}")
    assert missing == set(), (
        "the source tree builds paths that do not exist, which only the host "
        "running the step reaches:\n" + "\n".join(sorted(missing))
    )


def test_a_multi_segment_join_from_an_unknown_root_is_repository_relative() -> None:
    """A join like ``live / "src" / "x"`` names a repository path."""
    tree = ast.parse('def f(live):\n    return live / "src" / "missing-thing"\n')
    constants = _module_constants(tree)
    outer = max(
        (
            node
            for node in ast.walk(tree)
            if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div)
        ),
        key=lambda node: len(_joined_constants(node)[0]),
    )
    parts, root = _joined_constants(outer)
    assert "/".join(parts) == "src/missing-thing"
    assert _repository_relative(root, constants)


def test_a_multi_argument_constructor_names_every_component() -> None:
    """``Path("src", "nucleus", "x")`` names the same path as the joined form."""
    tree = ast.parse('def f():\n    return Path("src", "nucleus", "missing-thing")\n')
    constants = _module_constants(tree)
    call = next(
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
    )
    parts, root = _joined_constants(call)
    assert "/".join(parts) == "src/nucleus/missing-thing"
    assert _repository_relative(root, constants)


def test_a_join_from_an_unknown_root_names_a_tests_path() -> None:
    """A ``tests`` row under an unknown root is a repository path too."""
    tree = ast.parse('def f(live):\n    return live / "tests" / "fixtures" / "x"\n')
    constants = _module_constants(tree)
    outer = max(
        (
            node
            for node in ast.walk(tree)
            if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div)
        ),
        key=lambda node: len(_joined_constants(node)[0]),
    )
    parts, root = _joined_constants(outer)
    assert "/".join(parts) == "tests/fixtures/x"
    assert _repository_relative(root, constants)


def test_a_workflow_ignore_flag_names_its_path() -> None:
    """A pytest ``--ignore=tests/...`` token is a path this scan existence-checks."""
    assert _named_paths("pytest --ignore=tests/src/missing.py") == {
        "tests/src/missing.py"
    }


def test_every_workflow_ignore_flag_is_collected() -> None:
    """Every workflow ``--ignore=tests/...`` token reaches the existence scan."""
    collected: set[str] = set()
    for workflow in sorted(_WORKFLOWS.glob("*.yml")):
        text = workflow.read_text(encoding="utf-8")
        expected: set[str] = {
            token.removeprefix("--ignore=")
            for token in re.findall(r"--ignore=[^\s'\"]+", text)
            if token.removeprefix("--ignore=").startswith(_NAMED_PREFIXES)
        }
        named = _named_paths(text)
        assert expected <= named, f"{workflow.name} drops {sorted(expected - named)}"
        collected |= expected
    assert collected


def test_every_repository_path_a_workflow_names_exists() -> None:
    """A path a workflow command line names is in the checkout."""
    named: set[str] = set()
    missing: set[str] = set()
    for workflow in sorted(_WORKFLOWS.glob("*.yml")):
        found, absent = _unresolved(workflow)
        named |= found
        missing |= absent
    assert named, "no workflow names a repository path, so this scan cannot fail"
    assert missing == set(), (
        "a workflow runs a path that is not in the checkout, which only the "
        "matching runner reaches:\n" + "\n".join(sorted(missing))
    )


def _config_files(node: object) -> frozenset[str]:
    """Return every ``configFile`` value nested under a workflow ``with`` mapping."""
    if isinstance(node, Mapping):
        mapping = cast("Mapping[object, object]", node)
        found: set[str] = set()
        for key, value in mapping.items():
            if key == "with" and isinstance(value, Mapping):
                config = cast("Mapping[object, object]", value).get("configFile")
                if isinstance(config, str):
                    found.add(config)
            found.update(_config_files(value))
        return frozenset(found)
    if isinstance(node, list):
        found: set[str] = set()
        for item in cast("list[object]", node):
            found.update(_config_files(item))
        return frozenset(found)
    return frozenset()


def test_every_workflow_config_file_exists() -> None:
    """Every workflow ``with.configFile`` names a repository path that exists."""
    found: set[str] = set()
    for workflow in sorted(_WORKFLOWS.glob("*.yml")):
        text = workflow.read_text(encoding="utf-8")
        found.update(_config_files(yaml.safe_load(text)))
    assert ".commitlintrc.mjs" in found, "commitlint workflow configFile not parsed"
    missing = {name for name in found if not (_REPO_ROOT / name).exists()}
    assert missing == set(), (
        "a workflow points a runner at a config file that is not in the checkout:\n"
        + "\n".join(sorted(missing))
    )


def test_every_repository_path_a_hook_entry_names_exists() -> None:
    """A path a ``prek.toml`` entry names is in the checkout."""
    named, missing = _unresolved(_HOOK_CONFIG)
    assert named, "no hook entry names a repository path, so this scan cannot fail"
    assert missing == set(), (
        "a pre-push hook runs a path that is not in the checkout, which fails "
        "every push until someone passes --no-verify:\n" + "\n".join(sorted(missing))
    )
