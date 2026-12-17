"""Step 05: no package sits in two lockfile sections, and the allowlist justifies each entry.

The shell step read both files through ``jq`` and compared their keys. Reading
them here through :mod:`nucleus.core.jsonio` keeps every comparison in one
language, and each finding still names the file, the package it rejected, and
the sections that share it.

Section shape (non-empty, no placeholders) is ``lockfile.schema.json``'s job in
step 07, so this step owns only the cross-section overlap and the allowlist's
justifications.
"""

from collections.abc import Mapping
from pathlib import Path
from typing import cast

from nucleus.core import jsonio
from nucleus.core.jsonio import JSON
from nucleus_check import report
from nucleus_check.registration import StepContext

"""Public API of this module."""
__all__ = ("run",)

"""The lockfile whose sections must not share a package."""
_LOCKFILE = Path("src/lockfiles/lockfile.json")

"""The lifecycle-script allowlist that records one justification per package."""
_ALLOWLIST = Path("src/lockfiles/lifecycle-allowlist.json")

"""The suffixes that put a caller's path inside this step's scope."""
_SCOPED_SUFFIXES = ("/lockfile.json", "/lifecycle-allowlist.json")

"""The sections holding editor extensions, where one identifier in two is expected."""
_EDITOR_SECTIONS = frozenset(
    {"suggestions.cursor", "suggestions.vscode", "cursor", "vscode"}
)

# ref: allow-and-deny-lists.instructions.md#D1
"""The packages two sections may legitimately share."""
_OVERLAP_EXCEPTIONS = frozenset({"astral-sh.ty", "Windows"})


def run(context: StepContext, paths: tuple[str, ...]) -> int:
    """Validate the lockfile's sections and the allowlist, and return the verdict.

    A scoped run that named no lockfile path validates nothing and says so,
    because the rest of the tree is not this step's business. The two rules run
    in the order the shell ran them, and each finding is reported as it is
    found, so the output reads as one error per offending package.
    """
    if context.has_args and not _in_scope(paths):
        report.print_step_message(
            context, "0 lockfile files in scope — nothing to validate."
        )
        return 0
    errors = _section_errors(context) + _allowlist_errors(context)
    if errors:
        return 1
    report.print_step_message(context, "lockfile.json validation passed")
    return 0


def _in_scope(paths: tuple[str, ...]) -> bool:
    """Return whether any caller path names a file this step validates."""
    return any(path.endswith(_SCOPED_SUFFIXES) for path in paths)


def _section_errors(context: StepContext) -> int:
    """Report every package that spans two sections and return the verdict.

    The file is read from the checkout, not from the caller's paths: an overlap
    is a property of the lockfile as a whole, and a caller who scoped the run to
    the lockfile still gets the whole-file answer.
    """
    path = context.repo_root / _LOCKFILE
    if not path.is_file():
        report.print_step_error(context, f"lockfile.json not found at {_LOCKFILE}")
        return 1
    document = _read(context, path)
    if document is None:
        return 1
    body = _object(document)
    if body is None:
        report.print_step_error(context, f"{_LOCKFILE}: not a JSON object")
        return 1
    overlaps = _overlaps(body)
    for section, package in overlaps:
        report.print_step_error(
            context, f'ERROR: package "{package}" appears in both {section}'
        )
    if overlaps:
        packages = len({package for _, package in overlaps})
        report.print_step_error(
            context,
            f"lockfile.json has {packages} overlapping package(s) across sections",
        )
        return 1
    report.print_step_message(
        context, "lockfile.json consistency: no overlapping packages across sections"
    )
    return 0


def _allowlist_errors(context: StepContext) -> int:
    """Report every allowlist entry without a written justification."""
    path = context.repo_root / _ALLOWLIST
    if not path.is_file():
        report.print_step_error(
            context, f"lifecycle-allowlist.json not found at {_ALLOWLIST}"
        )
        return 1
    document = _read(context, path)
    if document is None:
        return 1
    body = _object(document)
    if body is None:
        report.print_step_error(
            context, "lifecycle-allowlist.json must be a JSON object"
        )
        return 1
    invalid = tuple(
        name for name, value in body.items() if not isinstance(value, str) or not value
    )
    for name in invalid:
        report.print_step_error(
            context,
            f'WARNING: lifecycle-allowlist.json: "{name}" has empty or '
            "non-string justification",
        )
    if invalid:
        report.print_step_error(
            context,
            f"lifecycle-allowlist.json validation failed with {len(invalid)} error(s)",
        )
        return 1
    report.print_step_message(
        context, f"lifecycle-allowlist.json: valid (entry count: {len(body)})"
    )
    return 0


def _read(context: StepContext, path: Path) -> JSON | None:
    """Return the JSON at ``path``, or ``None`` after reporting why it cannot be read."""
    try:
        return jsonio.read(path)
    except (OSError, ValueError) as error:
        report.print_step_error(context, str(error))
        return None


def _overlaps(document: Mapping[str, JSON]) -> tuple[tuple[str, str], ...]:
    """Return each (section, package) whose package another section also lists.

    A package in two editor sections is expected, so a group made only of those
    sections is not an overlap. The exceptions are shared on purpose, and the
    pairs stay in the shell's order: sections in file order, packages sorted
    within a section, then the three nested editor sections.
    """
    sections: dict[str, list[str]] = {}
    for section, package in _pairs(document):
        sections.setdefault(package, []).append(section)
    found: list[tuple[str, str]] = []
    for package in sorted(sections):
        listed = sections[package]
        if len(listed) < 2:
            continue
        if all(section in _EDITOR_SECTIONS for section in listed):
            continue
        if package in _OVERLAP_EXCEPTIONS:
            continue
        found.extend((section, package) for section in listed)
    return tuple(found)


def _pairs(document: Mapping[str, JSON]) -> tuple[tuple[str, str], ...]:
    """Return every (section, package) pair the lockfile lists.

    ``suggestions`` and ``ollama`` are skipped as sections because their keys
    are preceded by the sections they group, and the three editor collections
    inside ``suggestions`` are read as sections of their own.
    """
    pairs: list[tuple[str, str]] = []
    for section, value in document.items():
        body = _object(value)
        if section in ("suggestions", "ollama") or body is None:
            continue
        pairs.extend((section, package) for package in sorted(body))
    suggestions = _object(document.get("suggestions"))
    if suggestions is not None:
        for section, path in (
            ("suggestions.homebrew.masApps", ("homebrew", "masApps")),
            ("suggestions.cursor", ("cursor",)),
            ("suggestions.vscode", ("vscode",)),
        ):
            nested = _nested(suggestions, path)
            pairs.extend((section, package) for package in sorted(nested))
    return tuple(pairs)


def _nested(document: Mapping[str, JSON], path: tuple[str, ...]) -> Mapping[str, JSON]:
    """Return the object at ``path``, or an empty one when a step is absent.

    An absent section lists no packages. A section of the wrong shape is what
    ``lockfile.schema.json`` rejects in step 07, so it lists none here either.
    """
    current = document
    for name in path:
        value = _object(current.get(name))
        if value is None:
            return dict[str, JSON]()
        current = value
    return current


def _object(value: JSON) -> Mapping[str, JSON] | None:
    """Return ``value`` as a string-keyed object, or ``None`` when it is not one."""
    if not isinstance(value, Mapping):
        return None
    # WHY the cast: narrowing the recursive `JSON` alias's `Mapping` member drops
    # its type arguments, so name the shape the `isinstance` above just proved.
    return cast("Mapping[str, JSON]", value)
