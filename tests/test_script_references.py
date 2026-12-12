"""Every repository path a command builds names a file that is there.

``nucleus-bootstrap`` pointed at ``src/scripts/packages/install-pwsh-module.sh``
and ``nucleus-gc`` at ``scripts/logs.sh`` after the migration had ported both to
Python. The checkout still built, and only the host that ran the step found out,
because these paths execute before any dependency exists and nothing else reaches
them. The corpus is every module under ``src/``, and a tail resolves from the
repository root or from an ancestor of the module that builds it, which is where
``Path(__file__).resolve().parents[N]`` lands.
"""

import ast
from pathlib import Path

"""Public API of this test module (empty)."""
__all__ = ()

"""The repository root, from this file's location."""
_REPO_ROOT = Path(__file__).resolve().parents[1]

"""The source tree whose built paths a command executes."""
_SOURCE = _REPO_ROOT / "src"

"""The repository prefixes a path built here has to resolve under."""
_SCRIPT_ROOTS = ("scripts/", "src/scripts/")


def _joined_constants(node: ast.AST) -> list[str]:
    """Return the trailing string constants of one ``/`` join, in source order."""
    parts: list[str] = []
    current = node
    while isinstance(current, ast.BinOp) and isinstance(current.op, ast.Div):
        right = current.right
        if not (isinstance(right, ast.Constant) and isinstance(right.value, str)):
            break
        parts.append(right.value)
        current = current.left
    parts.reverse()
    return parts


def _bases(source: Path) -> tuple[Path, ...]:
    """Return every directory inside the repository that ``source`` can join from."""
    bases: list[Path] = []
    for candidate in (source.parent, *source.parents):
        if not candidate.is_relative_to(_REPO_ROOT):
            break
        bases.append(candidate)
    return tuple(bases)


def test_every_repository_path_a_command_builds_exists() -> None:
    """A built path under ``scripts/`` or ``src/scripts/`` names a real entry."""
    missing: list[str] = []
    for source in sorted(_SOURCE.rglob("*.py")):
        tree = ast.parse(source.read_text(encoding="utf-8"), filename=str(source))
        bases = _bases(source)
        for node in ast.walk(tree):
            relative = "/".join(_joined_constants(node))
            if not relative.startswith(_SCRIPT_ROOTS):
                continue
            if not any((base / relative).exists() for base in bases):
                missing.append(f"{source.relative_to(_REPO_ROOT)}: {relative}")
    assert missing == [], (
        "the source tree builds paths that do not exist, which only the host "
        "running the step reaches:\n" + "\n".join(missing)
    )
