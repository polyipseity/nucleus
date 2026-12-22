"""No test may reference a production user directory under ``src/users``.

Only ``default`` is the shared baseline. Production user directories are
discovered dynamically so this check names no real username itself.
"""

import os
import re
from collections.abc import Iterator
from pathlib import Path

from tests.scripts_support import REPO_ROOT

"""Public API of this test module (empty)."""
__all__ = ()

"""The directory holding production and default user overlays."""
_USERS_ROOT = REPO_ROOT / "src/users"

"""The repository test tree scanned for user references."""
_TESTS_ROOT = REPO_ROOT / "tests"


def _production_users() -> tuple[str, ...]:
    """Return the production user directory names, sorted, excluding default."""
    return tuple(
        sorted(
            path.name
            for path in _USERS_ROOT.iterdir()
            if path.is_dir() and path.name != "default"
        )
    )


def _test_files() -> Iterator[Path]:
    """Yield every file under the test tree, skipping ``__pycache__``."""
    # WHY prune __pycache__: a compiled module embeds the absolute checkout
    # path, which contains the production username and would match every user.
    for root, directories, file_names in os.walk(_TESTS_ROOT):
        directories[:] = sorted(name for name in directories if name != "__pycache__")
        for name in sorted(file_names):
            path = Path(root) / name
            if path.is_file():
                yield path


def _user_pattern(user: str) -> re.Pattern[bytes]:
    """Return the byte pattern matching ``user`` as a grep word."""
    escaped = re.escape(user.encode("utf-8"))
    return re.compile(rb"(?<![A-Za-z0-9_])" + escaped + rb"(?![A-Za-z0-9_])")


def _matching_lines(pattern: re.Pattern[bytes], data: bytes) -> list[tuple[int, str]]:
    """Return numbered lines of ``data`` that match ``pattern``."""
    hits: list[tuple[int, str]] = []
    for number, raw_line in enumerate(data.split(b"\n"), start=1):
        if pattern.search(raw_line):
            hits.append((number, raw_line.decode("utf-8", errors="replace")))
    return hits


def test_tests_do_not_reference_production_users() -> None:
    """No file under ``tests`` references a production user directory name."""
    failures: list[str] = []
    for user in _production_users():
        pattern = _user_pattern(user)
        for path in _test_files():
            data = path.read_bytes()
            # WHY skip binary files: bytecode and other binaries can embed the
            # checkout path too; only text can hold a real test reference.
            if b"\x00" in data:
                continue
            for number, line in _matching_lines(pattern, data):
                failures.append(
                    f"FAIL: tests must not reference production user '{user}': "
                    f"{path}:{number}:{line}"
                )
    assert not failures, "\n".join(failures)
