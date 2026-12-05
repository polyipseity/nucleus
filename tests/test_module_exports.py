"""AST test: every module has an __all__ tuple."""

import ast
import pathlib


def test_module_exports():
    root = pathlib.Path(__file__).parent.parent
    targets = []
    for pattern in ("src/nucleus*/**/*.py", "tests/**/*.py"):
        targets.extend(root.glob(pattern))
    for py_file in targets:
        if py_file.name == "__init__.py":
            continue
        if "tests" in str(py_file):
            continue
        tree = ast.parse(py_file.read_text())
        has_all = any(
            isinstance(node, ast.Assign)
            and any(
                isinstance(target, ast.Name) and target.id == "__all__"
                for target in node.targets
            )
            for node in ast.walk(tree)
        )
        assert has_all, f"{py_file} missing __all__"
