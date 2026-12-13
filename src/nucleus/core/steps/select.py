"""Scope narrowing, the skip reason, and ``--only-steps`` selection.

The mode is the runner's decision, taken here rather than in a step body:
the runner asks each declared mode whether the run's scope suits it,
and a step that read the tree as a whole never saw a scoped run at all. A
command selects by whatever key its surface publishes, so the key and the label
a caller reads are parameters rather than two copies of the loop.
"""

from collections.abc import Callable, Sequence

from nucleus.core.steps.registry import Mode, Step

"""Public API of this module."""
__all__ = ("UsageError", "scoped_run", "select", "skip_state", "skip_states")


class UsageError(Exception):
    """A caller mistake in a command's own arguments."""


def scoped_run(scoped: bool, paths: Sequence[str]) -> bool:
    """Return whether this run is narrower than the whole repository.

    ``--scoped`` narrows the run even with no paths, which means an empty scope
    rather than a whole-tree one, and naming paths narrows it by itself. Every
    reader of the distinction asks this function, so a runner's two uses of it
    cannot drift apart.
    """
    return scoped or bool(paths)


def skip_state[ContextT](
    step: Step[ContextT],
    *,
    scoped: bool,
    unmet: Callable[[str], bool] = lambda _token: False,
) -> str | None:
    """Return the state label for a step this run will not start, or ``None``.

    This is the runner's ``_step_run_state``: a ``full`` step reads the
    tree as a whole, so a scoped run skips it, a ``scoped`` step needs the
    caller's paths, so a whole-tree run skips it, and a declared prerequisite
    skips the step when ``unmet`` reports the token unsatisfied, naming that
    token. checked selection first and ran an explicitly selected step whatever
    its mode, so a caller only asks this about a step the caller did not name.
    """
    if step.mode is Mode.FULL and scoped:
        return f"not applicable (mode: {Mode.FULL.value})"
    if step.mode is Mode.SCOPED and not scoped:
        return f"not applicable (mode: {Mode.SCOPED.value})"
    for token in step.requires:
        if unmet(token):
            return f"not applicable (requires: {token})"
    return None


def skip_states[ContextT](
    steps: Sequence[Step[ContextT]],
    chosen: Sequence[Step[ContextT]],
    *,
    explicit: bool,
    scoped: bool,
    unmet: Callable[[str], bool] = lambda _token: False,
) -> dict[int, str | None]:
    """Return every step's skip state, keyed by number, as a run dispatches it.

    This is the one answer to what a run will start: the loop reads it to decide
    what to dispatch and to print the skip headers, and a command that must gate
    the run on its steps' declared tools reads it rather than deriving a second
    rule that could drift from the loop's. An explicitly selected step is
    ``None``, because ``--only-steps`` runs it whatever its mode or
    prerequisite; every other step asks :func:`skip_state`.
    """
    selection = {step.number for step in chosen}
    states: dict[int, str | None] = {}
    for step in steps:
        if explicit:
            states[step.number] = None if step.number in selection else "not-selected"
        else:
            states[step.number] = skip_state(step, scoped=scoped, unmet=unmet)
    return states


def select[ContextT](
    steps: Sequence[Step[ContextT]],
    tokens: Sequence[str],
    *,
    key: Callable[[Step[ContextT]], str],
    label: str,
) -> tuple[Step[ContextT], ...]:
    """Return ``steps`` named by ``tokens``, in the order the caller gave them.

    ``key`` is the name the surface accepts and ``label`` the noun a caller
    reads, so ``check`` selects a step number and ``test`` a step id. A token
    that names no discovered step is a usage error listing the known keys, and
    a repeated token runs once.
    """
    known = ", ".join(key(step) for step in steps)
    by_key = {key(step): step for step in steps}
    chosen: list[Step[ContextT]] = []
    seen: set[str] = set()
    for token in tokens:
        step = by_key.get(token)
        if step is None:
            raise UsageError(
                f"unknown step {label} '{token}' in --only-steps (known: {known})"
            )
        if token not in seen:
            chosen.append(step)
            seen.add(token)
    return tuple(chosen)
