"""Step 16: every log event fixture validates against its versioned schema.

The checker iterates the packaged schemas and their matching JSONL fixtures,
materializes each JSONL line as its own temporary ``.json`` document, and runs
``check-jsonschema`` once per schema plus ``--check-metaschema`` for each schema.
A missing validator is a hard failure, never a skip.
"""

import shutil
import tempfile
from pathlib import Path

from nucleus.core.steps import child
from nucleus_check import report
from nucleus_check.registration import StepContext

"""Public API of this module."""
__all__ = ("run",)

"""The directory holding the versioned log event schemas."""
_SCHEMAS = Path("src") / "nucleus_logs" / "schemas"

"""The directory holding the matching JSONL fixture files."""
_FIXTURES = Path("tests") / "fixtures" / "log-schemas"

"""The schema file suffix whose stem names its fixture file."""
_SCHEMA_SUFFIX = ".schema.json"


def run(context: StepContext, paths: tuple[str, ...]) -> int:
    """Validate each log event schema and its fixture lines, returning the verdict."""
    del paths
    if shutil.which("check-jsonschema") is None:
        report.print_step_error(
            context, "check-jsonschema is required but was not found in PATH"
        )
        return 1
    schemas = sorted((context.repo_root / _SCHEMAS).glob(f"*{_SCHEMA_SUFFIX}"))
    if not schemas:
        report.print_step_error(context, f"no log event schemas found under {_SCHEMAS}")
        return 1
    errors = 0
    with tempfile.TemporaryDirectory(prefix="nucleus-log-event-schemas-") as directory:
        temporary = Path(directory)
        for schema in schemas:
            fixture = (
                context.repo_root
                / _FIXTURES
                / (schema.name.removesuffix(_SCHEMA_SUFFIX) + ".jsonl")
            )
            errors += _fixture_errors(context, schema, fixture, temporary)
            completed = child.run(
                context, ("check-jsonschema", "--check-metaschema", str(schema))
            )
            if not completed.ok:
                errors += 1
    if errors:
        report.print_step_error(
            context, f"log event schema validation failed with {errors} error(s)"
        )
        return 1
    report.print_step_message(context, "log event schema validation passed.")
    return 0


def _fixture_errors(
    context: StepContext, schema: Path, fixture: Path, temporary: Path
) -> int:
    """Materialize ``fixture`` lines and validate them against ``schema``."""
    if not fixture.is_file():
        report.print_step_error(context, f"log event fixture not found: {fixture}")
        return 1
    lines = fixture.read_text(encoding="utf-8").splitlines()
    if not lines:
        report.print_step_error(context, f"log event fixture is empty: {fixture}")
        return 1
    files: list[str] = []
    for index, line in enumerate(lines):
        target = temporary / f"{schema.stem.removesuffix('.schema')}-{index:04d}.json"
        target.write_text(line, encoding="utf-8")
        files.append(str(target))
    completed = child.run(
        context,
        ("check-jsonschema", "--schemafile", str(schema), *files),
    )
    return 0 if completed.ok else 1
