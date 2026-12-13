"""Every repository path a command builds or a runner names is a file that is there.

``nucleus-bootstrap`` pointed at ``src/scripts/packages/install-pwsh-module.sh``
and ``nucleus-gc`` at ``scripts/logs.sh`` after the migration had ported both to
Python, and ``nucleus-bootstrap`` still dot-sourced
``src/platforms/Windows/modules/setup`` after that whole directory was deleted.
The checkout still built, and only the host that ran the step found out, because
these paths execute before any dependency exists and nothing else reaches them.
The corpus is every module under ``src/`` and ``scripts/``, and a tail resolves
from the repository root or from an ancestor of the module that builds it, which
is where ``Path(__file__).resolve().parents[N]`` lands. A path a constructor
builds from a literal, whether ``Path("src/modules") / "apps.json"`` or
``Path("src/modules/apps.json")``, is a repository path too. One that begins at a
home-relative module constant is not, however its later segments read.

Two more references are written as text rather than built, so no constructor can
carry them and the scan above never saw them: a workflow command line and a
``prek.toml`` hook entry. Both resolve from the checkout root, and both name a
script that only the host running it reaches, which is how
``scripts/test.ps1`` outlived its own deletion in the Windows CI step and in the
pre-push hook. The tokens below are read from those two files, and existence at
the checkout root is the whole rule.
"""

import ast
import re
from collections.abc import Mapping
from pathlib import Path

"""Public API of this test module (empty)."""
__all__ = ()

"""The repository root, from this file's location."""
_REPO_ROOT = Path(__file__).resolve().parents[1]

"""The trees whose built paths a command executes."""
_CORPUS = (_REPO_ROOT / "src", _REPO_ROOT / "scripts")

"""The repository directories a built path has to resolve under."""
_REPOSITORY_ROOTS = ("scripts", "src")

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

"""A path named as one token, which is how a command line and a hook entry spell it."""
_NAMED_PATH = re.compile(
    rf"(?:^|\s)(?P<path>(?:{'|'.join(map(re.escape, _NAMED_ROOTS))})/[^\s'\"]+)"
)

"""A path named from the checkout root, so the leading ``./`` has to come off first."""
_DOT_SLASH_PATH = re.compile(r"(?:^|\s)(?P<path>\./[^\s'\"]+)")


def _joined_constants(node: ast.AST) -> tuple[list[str], ast.AST]:
    """Return one ``/`` join's constants and the expression they extend.

    A path constructor's first literal is one of those constants, because
    ``Path("src") / "lockfiles"`` and ``Path("src/lockfiles")`` name the same
    tree as ``root / "src" / "lockfiles"``, and the earlier guard skipped both.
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
    leading = _leading_component(current)
    return ([leading, *parts] if leading is not None else parts), current


def _leading_component(node: ast.AST) -> str | None:
    """Return the literal first component a path constructor builds from."""
    match node:
        case ast.Call(
            func=ast.Name(id=constructor),
            args=[ast.Constant(value=str(first)), *_],
        ) if constructor in _PATH_CONSTRUCTORS:
            return first
        case _:
            return None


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
        case ast.Call(
            func=ast.Name(id=constructor),
            args=[ast.Constant(value=str(first)), *_],
        ) if constructor in _PATH_CONSTRUCTORS:
            return first.split("/", maxsplit=1)[0] in _REPOSITORY_ROOTS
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
    root, so ``./src#test`` is deliberately not one: the ``#`` names a flake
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
            if not relative.startswith(_REPOSITORY_PREFIXES):
                continue
            if not _repository_relative(root, constants):
                continue
            if not any((base / relative).exists() for base in bases):
                missing.add(f"{source.relative_to(_REPO_ROOT)}: {relative}")
    assert missing == set(), (
        "the source tree builds paths that do not exist, which only the host "
        "running the step reaches:\n" + "\n".join(sorted(missing))
    )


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


def test_every_repository_path_a_hook_entry_names_exists() -> None:
    """A path a ``prek.toml`` entry names is in the checkout."""
    named, missing = _unresolved(_HOOK_CONFIG)
    assert named, "no hook entry names a repository path, so this scan cannot fail"
    assert missing == set(), (
        "a pre-push hook runs a path that is not in the checkout, which fails "
        "every push until someone passes --no-verify:\n" + "\n".join(sorted(missing))
    )
