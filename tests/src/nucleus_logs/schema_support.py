"""Shared JSONL schema validation helpers for the logs test suites."""

import subprocess
import tempfile
from collections.abc import Sequence
from pathlib import Path

from tests.scripts_support import REPO_ROOT, capture

"""Public API of this test helper module."""
__all__ = (
    "FIXTURES",
    "fixture_lines",
    "schema_path",
    "validate_lines",
)

"""The fixture JSONL files, one per schema id."""
FIXTURES = REPO_ROOT / "tests" / "fixtures" / "log-schemas"

"""The schema files the check step validates."""
SCHEMAS = REPO_ROOT / "src" / "nucleus_logs" / "schemas"


def schema_path(schema_id: str) -> Path:
    """Return the schema file for ``schema_id`` (for example ``harness.v1``)."""
    return SCHEMAS / f"{schema_id}.schema.json"


def fixture_lines(schema_id: str) -> tuple[str, ...]:
    """Return the non-trailing lines of the ``schema_id`` fixture JSONL."""
    text = (FIXTURES / f"{schema_id}.jsonl").read_text(encoding="utf-8")
    return tuple(text.splitlines())


def validate_lines(
    checker: str, schema: Path, lines: Sequence[str]
) -> subprocess.CompletedProcess[str]:
    """Materialize ``lines`` as temp ``.json`` files and validate them against ``schema``."""
    with tempfile.TemporaryDirectory(prefix="nucleus-log-schema-") as directory:
        files: list[str] = []
        for index, line in enumerate(lines):
            target = Path(directory) / f"{index:04d}.json"
            target.write_text(line, encoding="utf-8")
            files.append(str(target))
        return capture((checker, "--schemafile", str(schema), *files))
