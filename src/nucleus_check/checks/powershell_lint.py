"""Step 02: PowerShell syntax validation, then the analyzer's lint pass.

Selection, path resolution, the syntax report, and the exit code live here. The
parser stays ``pwsh``, because parsing PowerShell is PowerShell's job and the
step reports what that parser found. The lint pass still runs the shell's
analyzer engine, because PSScriptAnalyzer, its settings file, and the process
fan-out it needs are PowerShell work; its output is passed through as the
analyzer wrote it.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import cast

from nucleus.core import jsonio, process
from nucleus.core.jsonio import JSON
from nucleus_check import report
from nucleus_check.registration import StepContext

"""Public API of this module."""
__all__ = ("run",)

"""The parser that reports PowerShell parse errors as one JSON array."""
_SYNTAX = Path(__file__).resolve().parent.parent / "scripts" / "pwsh-syntax.ps1"

"""The lint engine's path inside the checkout, which is the tree being checked."""
_ENGINE = Path("src") / "scripts" / "checks" / "check-pwsh.ps1"


@dataclass(frozen=True, slots=True)
class _Diagnostic:
    """One parse error, located in the file that carries it."""

    file: str
    line: int
    column: int
    message: str


def run(context: StepContext, paths: tuple[str, ...]) -> int:
    """Validate the PowerShell files in scope and return the check's exit code.

    A scoped run with no ``.ps1`` in scope checks nothing, which is what keeps
    the analyzer from falling back to the whole repository. ``paths`` arrives
    for symmetry with step 01; this step checks only the ``.ps1`` slice the
    context already split out of it.
    """
    if context.has_args and not context.powershell_paths:
        report.print_step_message(
            context, "0 PowerShell files in scope — syntax check not run."
        )
        return 0
    targets = context.powershell_paths if context.has_args else _tracked(context)
    if targets is None:
        return 1
    if not targets:
        report.print_step_message(context, "No PowerShell files to check.")
        return 0
    resolved = _resolved(context, targets)
    if resolved is None:
        return 1
    ordered = _ordered(resolved)
    code = _check_syntax(context, ordered)
    if code != 0:
        return code
    return _lint(context, ordered)


def _tracked(context: StepContext) -> tuple[str, ...] | None:
    """Return every tracked PowerShell file, or none after reporting why it cannot.

    ``git ls-files`` lists tracked files only, so an ignored path is already
    absent and no exclusion repeats ``.gitignore``. A submodule's files are not
    listed either, which is why the vendored trees need no exclusion here. The
    paths stay relative to the checkout, so the resolution below treats them
    like the caller's own.
    """
    completed = process.run(
        ("git", "-C", str(context.repo_root), "ls-files", "*.ps1"),
        cwd=context.repo_root,
        env=context.environment(),
        timeout=context.remaining(),
        check=False,
    )
    if not completed.ok:
        report.print_step_output(context, completed)
        report.print_step_error(
            context,
            "cannot list the tracked PowerShell files: git exited with status "
            f"{completed.returncode}",
        )
        return None
    return tuple(line for line in completed.stdout.splitlines() if line)


def _resolved(
    context: StepContext, targets: tuple[str, ...]
) -> tuple[Path, ...] | None:
    """Return ``targets`` as absolute paths, or none after reporting the missing ones.

    A caller may pass checkout-relative or absolute paths, so a relative one
    resolves against the checkout, not against this process's own directory.
    """
    resolved = tuple(
        Path(target) if Path(target).is_absolute() else context.repo_root / target
        for target in targets
    )
    missing = tuple(path for path in resolved if not path.exists())
    if missing:
        names = ", ".join(str(path) for path in missing)
        report.print_step_error(context, f"path not found: {names}")
        return None
    return resolved


def _ordered(resolved: tuple[Path, ...]) -> tuple[Path, ...]:
    """Return ``resolved`` sorted and deduplicated, which both children receive.

    The engine sorts and uniques its own list (``Sort-Object -Unique`` in
    ``src/scripts/checks/check-pwsh.ps1``), so this equality is belt-and-braces
    rather than load-bearing; keeping the two phases on one rule is what stops
    them drifting apart.
    """
    return tuple(sorted(set(resolved)))


def _check_syntax(context: StepContext, resolved: tuple[Path, ...]) -> int:
    """Parse ``resolved`` with ``pwsh``, report what it found, and return the verdict.

    The caller hands the paths over already sorted, which is what made the
    engine's report deterministic; each file's diagnostics then keep the order
    the parser reported them in.
    """
    completed = process.run(
        (
            "pwsh",
            "-NoLogo",
            "-NoProfile",
            "-NonInteractive",
            "-File",
            str(_SYNTAX),
            *(str(path) for path in resolved),
        ),
        cwd=context.repo_root,
        env=context.environment(),
        timeout=context.remaining(),
        check=False,
        # WHY: the parser leads its own process group, so the deadline takes a
        # pwsh grandchild with it instead of waiting on the pipes it holds.
        new_session=True,
    )
    if not completed.ok:
        report.print_step_output(context, completed)
        report.print_step_error(
            context,
            "PowerShell syntax check could not run: pwsh exited with status "
            f"{completed.returncode}",
        )
        return 1
    try:
        diagnostics = _parse(completed.stdout)
    except ValueError as error:
        report.print_step_error(context, str(error))
        return 1
    if diagnostics:
        for diagnostic in diagnostics:
            report.print_step_error(
                context,
                f"{diagnostic.file}:{diagnostic.line}:{diagnostic.column}: "
                f"{diagnostic.message}",
            )
        report.print_step_error(context, "PowerShell syntax check failed.")
        return 1
    report.print_step_message(
        context, f"PowerShell syntax check passed for {len(resolved)} files."
    )
    return 0


def _lint(context: StepContext, resolved: tuple[Path, ...]) -> int:
    """Run the engine's analyzer pass over ``resolved`` and return its exit code."""
    completed = process.run(
        (
            "pwsh",
            "-NoLogo",
            "-NoProfile",
            "-NonInteractive",
            "-File",
            str(context.repo_root / _ENGINE),
            "-OnlyStep",
            "PSSA",
            *(str(path) for path in resolved),
        ),
        cwd=context.repo_root,
        env=context.environment(),
        timeout=context.remaining(),
        check=False,
        new_session=True,
    )
    report.print_step_output(context, completed)
    if not completed.ok:
        report.print_step_error(
            context,
            "PowerShell analyzer pass failed: pwsh exited with status "
            f"{completed.returncode}",
        )
        return completed.returncode
    report.print_step_message(
        context, f"PowerShell analyzer pass passed for {len(resolved)} files."
    )
    return 0


def _parse(payload: str) -> tuple[_Diagnostic, ...]:
    """Return the parse errors ``pwsh`` reported, in the order it reported them.

    The parser prints one JSON array. An entry outside the documented shape is an
    error naming the payload: dropping it would report a file that does not parse
    as valid.
    """
    document = jsonio.loads(payload, source="pwsh-syntax.ps1")
    if not isinstance(document, list):
        raise ValueError("pwsh-syntax.ps1 returned no JSON array of diagnostics")
    found: list[_Diagnostic] = []
    for entry in document:
        if not isinstance(entry, Mapping):
            raise ValueError(
                f"pwsh-syntax.ps1 returned a diagnostic that is not an object: {entry!r}"
            )
        # WHY the cast: narrowing the recursive ``JSON`` alias's ``Mapping``
        # member leaves its key type unresolved, so name the shape that the
        # ``isinstance`` above just proved.
        record = cast("Mapping[str, JSON]", entry)
        file = record.get("file")
        line = record.get("line")
        column = record.get("column")
        message = record.get("message")
        if (
            not isinstance(file, str)
            or not isinstance(line, int)
            or not isinstance(column, int)
            or not isinstance(message, str)
        ):
            raise ValueError(
                f"pwsh-syntax.ps1 returned a malformed diagnostic: {record!r}"
            )
        found.append(_Diagnostic(file=file, line=line, column=column, message=message))
    return tuple(found)
