"""The NixOS post-activation job list and the reason it is empty."""

import ast
import pathlib

from nucleus_nixos import post_activation

"""Public API of this test module (empty)."""
__all__ = ()


def test_the_nixos_host_declares_no_job() -> None:
    """The NixOS activation hooks write the user payload as root, so nothing defers."""
    assert isinstance(post_activation.JOBS, tuple)
    assert post_activation.JOBS == ()


def test_the_empty_job_list_is_documented() -> None:
    """The module and its empty ``JOBS`` carry the reason it is empty."""
    source = pathlib.Path(post_activation.__file__).read_text(encoding="utf-8")
    tree = ast.parse(source)
    docstring = ast.get_docstring(tree)
    assert docstring is not None and docstring.strip(), "the module needs a docstring"
    position = next(
        index
        for index, node in enumerate(tree.body)
        if isinstance(node, ast.AnnAssign)
        and isinstance(node.target, ast.Name)
        and node.target.id == "JOBS"
    )
    above = tree.body[position - 1]
    assert isinstance(above, ast.Expr) and isinstance(above.value, ast.Constant), (
        "JOBS needs a docstring line above it"
    )
    line = above.value.value
    assert isinstance(line, str) and line.strip(), "the JOBS docstring is empty"


def test_a_job_has_the_module_dispatcher_it_needs() -> None:
    """A job needs the ``python -m nucleus_nixos <module>`` dispatcher the package ships."""
    package = pathlib.Path(post_activation.__file__).resolve().parent
    assert (package / "__main__.py").is_file()
