"""Tests for the canonical apply phase and step identities."""

import pytest

from nucleus.core import identity as identity_module
from nucleus_apply import stages

"""Public API of this test module (empty)."""
__all__ = ()

"""The canonical spelling every apply identity must carry."""
_CANONICAL = (
    (stages.AI, "ai", "AI"),
    (stages.CADDY, "caddy", "Caddy"),
    (stages.GC, "gc", "GC"),
    (stages.JELLYFIN, "jellyfin", "Jellyfin"),
    (stages.MANUAL, "manual", "manual"),
    (stages.MANUAL_STEPS, "manual-steps", "manual steps"),
    (stages.POST_ACTIVATION, "post-activation-user-jobs", "post-activation user jobs"),
    (stages.SOPS, "sops", "SOPS"),
    (stages.VM, "vm", "VM"),
)


@pytest.mark.parametrize(("identity", "id_value", "name_value"), _CANONICAL)
def test_apply_identities_carry_their_canonical_id_and_name(
    identity: identity_module.Identity, id_value: str, name_value: str
) -> None:
    """Each apply identity keeps the canonical kebab id and natural-casing display name."""
    assert identity == identity_module.Identity(id_value, name_value)


def test_post_activation_consumes_the_shared_user_jobs_identity() -> None:
    """Apply re-exports the shared post-activation user jobs record rather than a new name."""
    assert stages.POST_ACTIVATION is identity_module.USER_JOBS


def test_the_shared_records_are_re_exported_not_redefined() -> None:
    """The shared cross-package identities come from the one identity module."""
    assert stages.GC is identity_module.GC
    assert stages.CADDY is identity_module.CADDY
    assert stages.SVC is identity_module.SVC
    assert stages.VM is identity_module.VM
    assert stages.GIT_HOOKS is identity_module.GIT_HOOKS


def test_the_manual_phases_keep_their_order_and_the_manual_step_closes_the_roster() -> (
    None
):
    """The four phases stay in run order and the manual step is the last apply step."""
    assert tuple(phase.id for phase in stages.APPLY_PHASES) == (
        "pre-apply",
        "apply",
        "post-apply",
        "manual",
    )
    assert stages.APPLY_STEPS[-1] == stages.MANUAL_STEPS
    assert stages.MANUAL in stages.APPLY_PHASES


def test_every_apply_step_identity_is_valid_and_unique() -> None:
    """Every apply step carries a unique kebab id and a valid natural-casing name."""
    ids = [step.id for step in stages.APPLY_STEPS]
    assert len(ids) == len(set(ids))
    for step in stages.APPLY_STEPS:
        identity_module.Identity(step.id, step.name)


def test_identity_for_returns_the_phase_identity_of_its_id() -> None:
    """The phase lookup answers the exact record whose id was asked for."""
    assert stages.identity_for("manual") is stages.MANUAL
    assert stages.identity_for("health") is stages.HEALTH
    with pytest.raises(KeyError):
        stages.identity_for("post-activation")
