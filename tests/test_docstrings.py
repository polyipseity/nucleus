"""AST test: every module has a docstring."""

import ast
import pathlib


def test_docstrings():
    root = pathlib.Path(__file__).parent.parent
    targets = []
    for pattern in ("src/nucleus*/**/*.py", "tests/**/*.py"):
        targets.extend(root.glob(pattern))
    for py_file in targets:
        tree = ast.parse(py_file.read_text())
        assert tree.body and isinstance(tree.body[0], ast.Expr), (
            f"{py_file} missing docstring"
        )
