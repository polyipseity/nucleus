"""Step 07: every data file declares a schema and validates against it.

The shell step paired each file with its ``$schema`` through ``jq`` and ``yq``,
wrote the pairs into a temporary manifest, and ran ``check-jsonschema`` once per
schema. The pairing, the presence rule, and the exemption list live here now,
read through :mod:`nucleus.core.jsonio` and :mod:`nucleus.core.yamlio`. The
validator stays ``check-jsonschema``: the packaged vocabularies and the two
GitHub builtin schemas are what ``validates`` means here, so a second schema
engine would be a second answer to one question.

A ``$schema`` that is an ``http(s)`` URL is never fetched. This step runs
offline, and a check that needs the network is what ``--online`` gates; the file
still owes the declaration, which the presence rule enforces.
"""

from collections.abc import Mapping
from dataclasses import dataclass, replace
from fnmatch import fnmatch
from os.path import relpath
from pathlib import Path
from typing import cast

import yaml

from nucleus.core import jsonio, process, yamlio
from nucleus.core.jsonio import JSON
from nucleus_check import report
from nucleus_check.registration import StepContext

"""Public API of this module."""
__all__ = ("run",)

"""The GitHub workflow files, which the builtin workflow schema validates."""
_WORKFLOWS = Path(".github") / "workflows"

"""The literal bash leaves behind when no workflow matches, so the run still fails."""
_WORKFLOW_PATTERN = ".github/workflows/*.yml"

"""The dependabot configuration, validated by its own builtin schema."""
_DEPENDABOT = Path(".github") / "dependabot.yml"

"""The suffixes whose files this step pairs with a schema."""
_SUFFIXES = (".json", ".yml", ".yaml")

"""The files that owe no nucleus-owned ``$schema``.

SSOT for the A8 exception list: nucleus-owned data requires ``$schema`` because
we write our own schemas, while these external formats either carry a published
``$schema`` already or reject one being injected.
"""
# ref: allow-and-deny-lists.instructions.md#A8
_EXEMPT = (
    # Schema definitions, meta
    "*.schema.json",
    # External formats with no published schema
    "*/users/*/cursor/*.json",
    "*/users/*/iterm2/DynamicProfiles/*.json",
    "*/users/*/obsidian/*.json",
    "*/users/*/qtpass/*.json",
    "*/users/*/rimsort/*.json",
    "*/configs/camilladsp/*",
    "*/configs/camillagui-backend/*",
    "*/users/*/discord-music-rpc/*",
    "*/users/*/agents/hooks/*.json",
    "*/users/*/agents/skills/*/_meta.json",
    "*/configs/litellm/*",
    "*/users/*/hermes/plugins/*/plugin.yml",
    "*/users/*/claude/plugins/*/.claude-plugin/plugin.json",
    "*/users/*/claude/plugins/*/hooks/hooks.json",
    "*/users/*/claude/.claude-plugin/marketplace.json",
    "*/users/*/vscode/mcp.json",
    "*/users/*/vscode/chatLanguageModels*.json",
    "*/.sops.yaml",
    "*/.yamllint.yml",
    # Harness slot payloads merged into external config
    # ref: allow-and-deny-lists.instructions.md#A8
    "*/users/*/pi/litellm-models.json",
    "*/users/*/opencode/litellm-provider.json",
    "*/users/*/claude/litellm-env.json",
    "*/users/*/vscode/litellm-entry.json",
    "*/users/*/copilot/litellm-providers.json",
    # Infrastructure
    "*/vendor/*",
    "*/secrets/*",
    "*/.github/*",
)


@dataclass(frozen=True, slots=True)
class _File:
    """One file in scope and the document it parsed to."""

    path: Path
    document: JSON


def run(context: StepContext, paths: tuple[str, ...]) -> int:
    """Validate the data files in scope and return the check's exit code.

    A whole-tree run reads the prepared JSON and YAML lists; a scoped run reads
    the data files among ``paths`` and drops the ones the exemption list covers,
    because those owe no nucleus-owned ``$schema`` at all. Either way the GitHub
    workflows and the dependabot configuration are validated, as the shell
    validated them on every run.
    """
    files, errors = _documents(context, _scope(context, paths))
    errors += _presence_errors(context, files)
    errors += _validation_errors(context, files)
    errors += _github_errors(context)
    if errors:
        report.print_step_error(
            context, f"schema validation failed with {errors} error(s)"
        )
        return 1
    report.print_step_message(context, "schema validation passed.")
    return 0


def _scope(context: StepContext, paths: tuple[str, ...]) -> tuple[Path, ...]:
    """Return the files this run must read.

    A whole-tree run takes the prepared lists whole, including the files the
    presence rule exempts: a file that declares a schema is still validated
    against it, which is how the schema definitions' own ``$schema`` is
    checked. A scoped run takes the caller's data files and drops the exempt
    ones before either rule sees them.
    """
    if not context.has_args:
        return tuple(
            context.repo_root / entry
            for entry in (*context.cached_json_paths, *context.cached_yaml_paths)
        )
    selected: list[Path] = []
    for raw in paths:
        if not raw.endswith(_SUFFIXES):
            continue
        candidate = Path(raw)
        resolved = candidate if candidate.is_absolute() else context.repo_root / raw
        # WHY resolve: the exemption patterns are written against the path a file
        # really lives at, so a caller's relative or symlinked spelling still
        # matches the entry that names it.
        path = resolved.resolve()
        if _exempt(path):
            continue
        selected.append(path)
    return tuple(selected)


def _documents(
    context: StepContext, files: tuple[Path, ...]
) -> tuple[tuple[_File, ...], int]:
    """Parse ``files`` once and return them with the count that could not be read.

    A file that cannot be parsed is reported and counted instead of skipped: a
    file this step cannot read has not been shown to declare a schema, and
    passing it silently is the failure the presence rule exists to catch.
    """
    parsed: list[_File] = []
    errors = 0
    for path in files:
        try:
            parsed.append(_File(path=path, document=_read(path)))
        except (OSError, TypeError, ValueError, yaml.YAMLError) as error:
            report.print_step_error(context, str(error))
            errors += 1
    return tuple(parsed), errors


def _read(path: Path) -> JSON:
    """Parse ``path`` as JSON or YAML, by its suffix."""
    if path.suffix == ".json":
        return jsonio.read(path)
    return yamlio.read(path)


def _presence_errors(context: StepContext, files: tuple[_File, ...]) -> int:
    """Report every non-exempt file whose ``$schema`` is missing or empty.

    A JSON file whose root is an array or a primitive carries no root-level
    ``$schema``, so it owes none. A YAML document that is not a mapping reports
    the missing key instead, which is the answer its probe could give.
    """
    errors = 0
    for entry in files:
        if _exempt(entry.path):
            continue
        if entry.path.suffix == ".json" and _object(entry.document) is None:
            continue
        body = _object(entry.document)
        shown = _relative(context, entry.path)
        if body is None or "$schema" not in body:
            report.print_step_error(context, f"Missing $schema in {shown}")
            errors += 1
            continue
        if not _schema_text(body["$schema"]):
            report.print_step_error(
                context,
                f"Invalid $schema in {shown}: must be a non-empty string",
            )
            errors += 1
    return errors


def _relative(context: StepContext, path: Path) -> str:
    """Return ``path`` relative to the repository root, without a ``./`` prefix.

    Every list the shell read was relative to the checkout, while this step
    resolves what it reads against the checkout itself. ``relpath`` also covers a
    caller's path outside the checkout, which ``relative_to`` would refuse.
    """
    return relpath(path, start=context.repo_root)


def _validation_errors(context: StepContext, files: tuple[_File, ...]) -> int:
    """Validate each file against the schema it names and return the failure count.

    The files are grouped by resolved schema and the groups are validated in
    schema order, so one invocation covers every file that shares a schema and
    the run's output stays ordered without a temporary manifest.
    """
    pairs: list[tuple[str, Path]] = []
    for entry in files:
        body = _object(entry.document)
        if body is None:
            continue
        declared = _schema_text(body.get("$schema"))
        if not declared or _is_url(declared):
            continue
        pairs.append((_resolve(entry.path, declared), entry.path))
    errors = 0
    ordered = sorted(pairs)
    index = 0
    while index < len(ordered):
        schema = ordered[index][0]
        group: list[Path] = []
        while index < len(ordered) and ordered[index][0] == schema:
            group.append(ordered[index][1])
            index += 1
        errors += _validator(
            context,
            ("--schemafile", schema, *(str(path) for path in group)),
        )
    return errors


def _github_errors(context: StepContext) -> int:
    """Validate the workflows and the dependabot configuration, always in that order."""
    workflows = tuple(sorted((context.repo_root / _WORKFLOWS).glob("*.yml")))
    targets = (
        tuple(str(path) for path in workflows)
        if workflows
        # WHY the literal pattern: bash leaves an unmatched glob alone and the
        # validator then reports the missing file, while passing no path at all
        # would make it read standard input and wait for a terminal.
        else (_WORKFLOW_PATTERN,)
    )
    errors = _validator(
        context, ("--builtin-schema", "vendor.github-workflows", *targets)
    )
    errors += _validator(
        context,
        (
            "--builtin-schema",
            "vendor.dependabot",
            str(context.repo_root / _DEPENDABOT),
        ),
    )
    return errors


def _validator(context: StepContext, arguments: tuple[str, ...]) -> int:
    """Run ``check-jsonschema`` with ``arguments`` and return 1 when the batch failed.

    The validator's own report goes out as it wrote it, and each diagnostic line
    is reported as this step's error, so a failure reads as one F1 line per
    finding rather than as an unprefixed block.
    """
    completed = process.run(
        ("check-jsonschema", *arguments),
        cwd=context.repo_root,
        env=context.environment(),
        timeout=context.remaining(),
        check=False,
        # WHY: the validator leads its own process group, so the deadline takes
        # anything it started along with it instead of leaking the pipes.
        new_session=True,
    )
    report.print_step_output(context, replace(completed, stderr=""))
    for line in completed.stderr.splitlines():
        report.print_step_error(context, line)
    return 0 if completed.ok else 1


def _resolve(path: Path, declared: str) -> str:
    """Return the schema path ``declared`` names, relative to the file that names it.

    A relative ``$schema`` is written beside the data file, so it resolves
    against that file's directory; anything else is passed through as written,
    exactly as the shell passed it. The path is left unnormalized so ``..``
    segments reach the validator the way the file wrote them.
    """
    if declared.startswith(("./", "../")):
        return str(path.parent / declared)
    return declared


def _schema_text(value: JSON) -> str:
    """Return the text a ``$schema`` value carries, empty when it carries none.

    A ``$schema`` is a string in every schema this tree uses. Any other non-null
    scalar is rendered as its text so the presence rule can still judge it
    non-empty, and the validator then rejects the path it names.
    """
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    return jsonio.dumps(value).strip()


def _is_url(declared: str) -> bool:
    """Return whether ``declared`` names a remote schema this run must not fetch."""
    return declared.startswith(("http://", "https://"))


def _exempt(path: Path) -> bool:
    """Return whether ``path`` is on the exemption list."""
    text = str(path)
    return any(fnmatch(text, pattern) for pattern in _EXEMPT)


def _object(value: JSON) -> Mapping[str, JSON] | None:
    """Return ``value`` as a string-keyed object, or ``None`` when it is not one."""
    if not isinstance(value, Mapping):
        return None
    # WHY the cast: narrowing the recursive `JSON` alias's `Mapping` member drops
    # its type arguments, so name the shape the `isinstance` above just proved.
    return cast("Mapping[str, JSON]", value)
