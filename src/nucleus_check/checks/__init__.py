"""The Python check steps, as one readable table from step number to body.

Each step module beside this one implements a step; this table is the only place the
numbers and display names live, so the registry order, the
``--list-steps`` output, and the modules cannot drift apart.

A step that reads the tree as a whole declares ``Mode.FULL``: the runner then
skips it in a scoped run rather than letting registry content the caller never
asked about decide the run's verdict. A step whose tool cannot exist on a host
declares ``requires``: the flake evaluation needs Nix, which Windows does not
have, so it is skipped there rather than failing on a missing binary.
"""

from nucleus.core.steps import Mode, Step
from nucleus_check.checks import (
    activation_sources,
    app_registry,
    code_formatting,
    completions_fresh,
    lockfile_validation,
    log_event_schemas,
    nix_flake_eval,
    powershell_lint,
    python_lint,
    python_type_check,
    repo_policy_data,
    repo_policy_grep,
    repo_policy_pattern,
    schema_validation,
    service_registry,
)
from nucleus_check.registration import REGISTRY, StepFn, registered

"""Public API of this module: the populated registry, read by the runner."""
__all__ = ("registered",)

"""The steps this package implements: number, kebab id, display name, mode, body, prerequisite tokens."""
_STEPS: tuple[tuple[int, str, str, Mode, StepFn, tuple[str, ...]], ...] = (
    (
        1,
        "code-formatting",
        "code formatting and linting",
        Mode.ANY,
        code_formatting.run,
        (),
    ),
    (
        2,
        "powershell-syntax",
        "PowerShell syntax",
        Mode.ANY,
        powershell_lint.run,
        (),
    ),
    (
        3,
        "nix-flake-eval",
        "Nix flake evaluation and managed config keys",
        Mode.ANY,
        nix_flake_eval.run,
        ("nix",),
    ),
    (4, "python-lint", "Python lint with ruff", Mode.ANY, python_lint.run, ()),
    (
        5,
        "lockfile-validation",
        "lockfile validation",
        Mode.ANY,
        lockfile_validation.run,
        (),
    ),
    (
        6,
        "python-type-check",
        "Python type check with ty",
        Mode.ANY,
        python_type_check.run,
        (),
    ),
    (
        7,
        "schema-validation",
        "schema validation for JSON and YAML",
        Mode.ANY,
        schema_validation.run,
        (),
    ),
    (
        8,
        "service-registry",
        "service registry validation",
        Mode.FULL,
        service_registry.run,
        (),
    ),
    (
        10,
        "completions-freshness",
        "completions freshness",
        Mode.FULL,
        completions_fresh.run,
        (),
    ),
    (
        11,
        "repo-policy-grep",
        "repository policy grep rules",
        Mode.ANY,
        repo_policy_grep.run,
        (),
    ),
    (
        12,
        "repo-policy-pattern",
        "repository policy pattern rules",
        Mode.ANY,
        repo_policy_pattern.run,
        (),
    ),
    (
        13,
        "repo-policy-data",
        "repository policy data rules",
        Mode.ANY,
        repo_policy_data.run,
        (),
    ),
    (
        15,
        "app-registry",
        "app auto-start registry validation",
        Mode.FULL,
        app_registry.run,
        (),
    ),
    (
        16,
        "log-event-schemas",
        "log event schema validation",
        Mode.FULL,
        log_event_schemas.run,
        (),
    ),
    (
        17,
        "activation-sources",
        "activation source closure",
        Mode.FULL,
        activation_sources.run,
        (),
    ),
)


def _register_all() -> None:
    """Record every step in ``_STEPS``, so the loop leaves no module globals."""
    for number, step_id, name, mode, run, requires in _STEPS:
        REGISTRY.register(
            Step(
                number=number,
                id=step_id,
                name=name,
                run=run,
                mode=mode,
                requires=requires,
            )
        )


_register_all()
