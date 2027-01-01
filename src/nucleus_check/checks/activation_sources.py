"""Step 17: every repository path the activation names exists in the checkout.

A step that names a path the tree does not hold aborts a switch partway through,
and no other step reads those paths. The Pi seeds and the harness payload pins
are imported from the code that uses them: the seeds from
:mod:`nucleus_utils.agents` and the pins from the harness-model registry the
merge reads. The LinearMouse file and the rv entry are Nix-derived strings
restated here from their owners, ``src/nucleus_macos/platform/default.nix`` and
``src/nucleus_utils/agents.nix``, because no Python import can read a Nix
expression. The rv entry is required rather than tolerated: a module that drops
it stops gating the Windows-only sync. The rv manifest and lockfile are read
through :mod:`nucleus.core.rv_packages`, so the step holds no second parser: a
missing lockfile, a missing or malformed manifest, or a declared package its
rows lack fails the step. Every source is spelled with POSIX separators by its
owner, so the step compares and reports one spelling on every host. Every
failure is reported in one run, so one commit can fix the whole set.
"""

import re
from collections.abc import Mapping
from pathlib import Path

from nucleus.core import harness_models, jsonio, rv_packages
from nucleus.core.jsonio import JSON
from nucleus.core.tree import split_lines
from nucleus_check import report
from nucleus_check.registration import StepContext
from nucleus_utils import agents

"""Public API of this module."""
__all__ = ("run",)

"""
The LinearMouse config the macOS activation links instead of deploying a copy.

The path is selected by ``src/nucleus_macos/platform/default.nix``.
"""
_LINEARMOUSE = "src/users/default/linearmouse/linearmouse.json"

"""The POSIX Home Manager module whose activation entries this step reads."""
_POSIX_MODULE = Path("src", "nucleus_utils", "agents.nix")

"""The entry in that module that runs the Windows-only rv sync."""
_RV_ENTRY = "provisionRvPackages"

"""The host test the entry must be gated on, since CRAN is unreachable from POSIX."""
_RV_TEST = "pkgs.stdenv.hostPlatform.isWindows"

"""
The wrap that must guard the entry: ``lib.mkIf`` applied to exactly that test.

The operator between ``lib.mkIf`` and the test is captured because a negated test
(``!pkgs.stdenv.hostPlatform.isWindows``) runs the sync exactly where it must not
run, and a bare mention of the token is satisfied by any other expression.
"""
_RV_GUARD = re.compile(rf"lib\.mkIf\s+(?P<operator>\W*){re.escape(_RV_TEST)}\b")

"""
A Nix block or line comment, dropped before the guard is searched for.

A host test a comment mentions guards nothing, so the scan reads code only. An
unterminated block comment in the window runs to its end, which drops the rest.
"""
_RV_COMMENT = re.compile(r"/\*.*?(?:\*/|\Z)|#[^\n]*", re.DOTALL)

"""
The entry's assignment on a line of its own, which opens the declaration.

The leading whitespace is anchored at the line's start, so a declaration that a
leading ``#`` comments out does not open one.
"""
_RV_DECLARATION = re.compile(rf"^\s*{_RV_ENTRY}\s*=")

"""How many lines from the declaration the wrapping host test may sit below."""
_RV_WINDOW = 2

"""The rv lockfile's repository path, spelled from the module that owns it."""
_RV_LOCKFILE = (rv_packages._PROJECT_DIR / rv_packages._LOCKFILE).as_posix()

"""The rv manifest's repository path, spelled from the module that owns it."""
_RV_MANIFEST = (rv_packages._PROJECT_DIR / rv_packages._MANIFEST).as_posix()


def run(context: StepContext, paths: tuple[str, ...]) -> int:
    """Report every activation source the checkout lacks and return the verdict.

    The step declares ``Mode.FULL``, so the runner never starts it in a scoped
    run: a named source is absent from the whole tree or it is not absent at all,
    which leaves ``paths`` with nothing to narrow.
    """
    del paths
    problems = (
        *_source_problems(context.repo_root),
        *_payload_problems(context.repo_root),
        *_rv_problems(context.repo_root),
        *_rv_lockfile_problems(context.repo_root),
    )
    for problem in problems:
        report.print_step_error(context, problem)
    if problems:
        report.print_step_error(
            context, f"activation source closure failed, error count {len(problems)}"
        )
        return 1
    report.print_step_message(context, "every activation source resolves.")
    return 0


def _source_problems(root: Path) -> tuple[str, ...]:
    """Return one message per named source the checkout does not hold."""
    return tuple(
        f"{path}: activation source not found"
        for path in _sources()
        if not (root / path).exists()
    )


def _sources() -> tuple[str, ...]:
    """Return the repo-relative paths the activation names from its own constants."""
    return (
        harness_models._REGISTRY.as_posix(),
        _LINEARMOUSE,
        *(agents._pi_source(entry) for entry in agents._PI_SEEDS),
        agents._pi_source((agents._WEB_SEARCH,)),
    )


def _payload_problems(root: Path) -> tuple[str, ...]:
    """Return the registry's own read failure, else one message per absent payload pin.

    A row the schema would reject contributes no pin: step 7 owns that verdict,
    and restating the schema here would give the registry two owners.
    """
    registry = harness_models._REGISTRY.as_posix()
    path = root / harness_models._REGISTRY
    if not path.is_file():
        return ()
    try:
        document = jsonio.read(path)
    except (OSError, ValueError) as error:
        return (f"{registry}: cannot be read: {error}",)
    if not isinstance(document, Mapping):
        return (f"{registry}: not a JSON object",)
    rows = document.get("harnesses")
    if not isinstance(rows, list):
        return (f"{registry}: declares no harnesses list",)
    return tuple(
        f"{pin}: activation source not found"
        for row in rows
        for pin in _pinned(row)
        if not (root / pin).exists()
    )


def _pinned(row: JSON) -> tuple[str, ...]:
    """Return the payload paths one registry row pins, whether a string or a host map."""
    payload = row.get("payload") if isinstance(row, Mapping) else None
    if isinstance(payload, str):
        return (payload,)
    if isinstance(payload, Mapping):
        return tuple(value for value in payload.values() if isinstance(value, str))
    return ()


def _rv_problems(root: Path) -> tuple[str, ...]:
    """Return the POSIX module's own failure, else its rv entry's guard verdict.

    The declaration is required: a module that drops the entry stops gating the
    Windows-only sync, and a host that has no CRAN reach has nothing to sync
    from, so a missing declaration is a failure rather than a passing state. The
    declaration's window satisfies the rule in code only, and only through
    ``lib.mkIf`` applied to the Windows host test without negation: any other
    expression that mentions the test, the negated test included, leaves the sync
    running on every host. Every declaration is read, because ``lib.mkMerge``
    lets one module carry a gated declaration beside an ungated one.
    """
    module = _POSIX_MODULE.as_posix()
    path = root / _POSIX_MODULE
    if not path.is_file():
        return (f"{module}: activation module not found",)
    try:
        lines = split_lines(path.read_text(encoding="utf-8"))
    except OSError as error:
        return (f"{module}: cannot be read: {error}",)
    declared = False
    for index, line in enumerate(lines):
        if _RV_DECLARATION.search(line) is None:
            continue
        declared = True
        window = _RV_COMMENT.sub("", "\n".join(lines[index : index + _RV_WINDOW]))
        guard = _RV_GUARD.search(window)
        if guard is None:
            return (
                (
                    f"{module}:{index + 1}: {_RV_ENTRY} declaration reads "
                    f"{line.strip()!r}, and neither it nor the following "
                    f"{_RV_WINDOW - 1} line(s) applies lib.mkIf to {_RV_TEST}"
                ),
            )
        if "!" in guard["operator"]:
            return (
                (
                    f"{module}:{index + 1}: {_RV_ENTRY} declaration reads "
                    f"{line.strip()!r}, and wraps it in lib.mkIf "
                    f"{guard['operator']}{_RV_TEST}, which negates the host test"
                ),
            )
    if declared:
        return ()
    return (
        (
            f"{module}: no {_RV_ENTRY} declaration, so nothing gates the "
            f"Windows-only rv sync on {_RV_TEST}"
        ),
    )


def _rv_lockfile_problems(root: Path) -> tuple[str, ...]:
    """Return the rv lockfile's absence, else one message per package it drops.

    The lockfile is read first, so an absent one is the failure even when the
    manifest is absent too: the sync runs against the committed lockfile, and a
    checkout that carries neither has nothing for a Windows host to sync. A
    package the manifest lists twice is reported once, so no duplicate line
    inflates the error count.
    """
    try:
        locked = rv_packages.locked_packages(root)
    except rv_packages.RvPackagesError as cause:
        return (f"{_RV_LOCKFILE}: {cause}",)
    try:
        declared = rv_packages.declared_packages(root)
    except rv_packages.RvPackagesError as cause:
        return (f"{_RV_MANIFEST}: {cause}",)
    # WHY dict.fromkeys: a manifest that repeats a package must not print the
    # same uncovered line twice, and the first mention keeps the manifest order.
    return tuple(
        f"{_RV_LOCKFILE}: declared rv package '{package}' is not covered"
        for package in dict.fromkeys(declared)
        if package not in locked
    )
