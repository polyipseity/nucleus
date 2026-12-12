"""Every repository path the bootstrap builds names a file that is there.

The PowerShell-module step pointed at ``src/scripts/packages/install-pwsh-module.sh``
after the migration had ported it to ``nucleus-packages``, and the checkout still
built: only a fresh machine running bootstrap reached the spawn, and it stopped
with a missing file. The step runs before any dependency exists, so nothing else
in the suite executes the same path. These cases read the package's own source
instead, so a deleted script is caught at the deletion.
"""

import ast
from pathlib import Path

"""Public API of this test module (empty)."""
__all__ = ()

"""The repository root, from this file's location."""
_REPO_ROOT = Path(__file__).resolve().parents[2]

"""The package whose built paths a provisioning run executes."""
_PACKAGE = _REPO_ROOT / "src" / "nucleus_bootstrap"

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


def test_every_repository_path_the_bootstrap_builds_exists() -> None:
    """A built path under ``scripts/`` or ``src/scripts/`` names a real file."""
    missing: list[str] = []
    for source in sorted(_PACKAGE.glob("*.py")):
        tree = ast.parse(source.read_text(encoding="utf-8"), filename=str(source))
        for node in ast.walk(tree):
            relative = "/".join(_joined_constants(node))
            if not relative.startswith(_SCRIPT_ROOTS):
                continue
            if not (_REPO_ROOT / relative).exists():
                missing.append(f"{source.relative_to(_REPO_ROOT)}: {relative}")
    assert missing == [], (
        "the bootstrap builds paths that do not exist, which only a fresh "
        "machine reaches:\n" + "\n".join(missing)
    )
