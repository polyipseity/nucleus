"""Every repository path a command builds names a file that is there.

``nucleus-bootstrap`` pointed at ``src/scripts/packages/install-pwsh-module.sh``
and ``nucleus-gc`` at ``scripts/logs.sh`` after the migration had ported both to
Python, and ``nucleus-bootstrap`` still dot-sourced
``src/platforms/Windows/modules/setup`` after that whole directory was deleted.
The checkout still built, and only the host that ran the step found out, because
these paths execute before any dependency exists and nothing else reaches them.
The corpus is every module under ``src/``, and a tail resolves from the
repository root or from an ancestor of the module that builds it, which is where
``Path(__file__).resolve().parents[N]`` lands. A path a constructor builds from a
literal, whether ``Path("src/modules") / "apps.json"`` or
``Path("src/modules/apps.json")``, is a repository path too. One that begins at a
home-relative module constant is not, however its later segments read.
"""

import ast
from collections.abc import Mapping
from pathlib import Path

"""Public API of this test module (empty)."""
__all__ = ()

"""The repository root, from this file's location."""
_REPO_ROOT = Path(__file__).resolve().parents[1]

"""The source tree whose built paths a command executes."""
_SOURCE = _REPO_ROOT / "src"

"""The repository directories a path built here has to resolve under."""
_REPOSITORY_ROOTS = ("scripts", "src")

"""The prefixes one of those directories gives a built path's tail."""
_REPOSITORY_PREFIXES = tuple(f"{root}/" for root in _REPOSITORY_ROOTS)

"""The constructors that build an absolute or relative tree from literal parts."""
_PATH_CONSTRUCTORS = ("Path", "PurePath", "PurePosixPath", "PureWindowsPath")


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


def test_every_repository_path_a_command_builds_exists() -> None:
    """A built path under ``scripts/`` or ``src/`` names a real entry."""
    missing: set[str] = set()
    for source in sorted(_SOURCE.rglob("*.py")):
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
