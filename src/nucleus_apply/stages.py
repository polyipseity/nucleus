"""The identities every ``nucleus apply`` phase and step prints in the console and log.

The identities another package also consumes come from
:mod:`nucleus.core.identity` and are re-exported here, so one concept has one
record and one display name.
"""

from nucleus.core.identity import (
    AI,
    CADDY,
    GC,
    GIT_HOOKS,
    SOPS,
    SVC,
    USER_JOBS,
    VM,
    Identity,
)

"""Public API of this module."""
__all__ = (
    "ACTIVATION",
    "AI",
    "APPLY",
    "APPLY_HISTORY",
    "APPLY_PHASES",
    "APPLY_STEPS",
    "CADDY",
    "DEVSHELL",
    "FLAKE_INPUTS",
    "GC",
    "GIT_HOOKS",
    "HEALTH",
    "HEALTH_CHECK",
    "HEALTH_PHASES",
    "HOST_KEYS",
    "JELLYFIN",
    "LINUX_BUILDER",
    "MANUAL",
    "MANUAL_STEPS",
    "MENU_BAR",
    "POST_ACTIVATION",
    "POST_APPLY",
    "PRE_APPLY",
    "PRE_BUILD",
    "REPAIR_GATES",
    "REPLICA_SYNC",
    "REPO_ROOT",
    "SERVICE_GATES",
    "SOPS",
    "SVC",
    "SWITCH",
    "VM",
    "identity_for",
)

"""The activation hook identity."""
ACTIVATION = Identity("activation", "activation")

"""The configuration switch phase."""
APPLY = Identity("apply", "apply")

"""The apply history record identity."""
APPLY_HISTORY = Identity("apply-history", "apply history")

"""The devShell pin identity."""
DEVSHELL = Identity("devshell", "devshell")

"""The flake inputs pin identity."""
FLAKE_INPUTS = Identity("flake-inputs", "flake inputs")

"""The standalone health check identity."""
HEALTH = Identity("health", "health")

"""The apply-time health check identity."""
HEALTH_CHECK = Identity("health-check", "health check")

"""The host keys identity."""
HOST_KEYS = Identity("host-keys", "host keys")

"""The Jellyfin sync identity."""
JELLYFIN = Identity("jellyfin", "Jellyfin")

"""The Linux builder identity."""
LINUX_BUILDER = Identity("linux-builder", "linux builder")

"""The host manual identity."""
MANUAL = Identity("manual", "manual")

"""The manual step the manual phase prints under."""
MANUAL_STEPS = Identity("manual-steps", "manual steps")

"""The menu bar integration identity."""
MENU_BAR = Identity("menu-bar", "menu bar")

"""The post-activation user jobs identity, shared with the job runner."""
POST_ACTIVATION = USER_JOBS

"""The post-apply phase."""
POST_APPLY = Identity("post-apply", "post-apply")

"""The pre-apply phase."""
PRE_APPLY = Identity("pre-apply", "pre-apply")

"""The pre-build identity."""
PRE_BUILD = Identity("pre-build", "pre-build")

"""The service gates repair identity."""
REPAIR_GATES = Identity("repair-gates", "repair service gates")

"""The replica sync identity."""
REPLICA_SYNC = Identity("replica-sync", "replica sync")

"""The repository root identity."""
REPO_ROOT = Identity("repo-root", "repo root")

"""The service gates identity."""
SERVICE_GATES = Identity("service-gates", "service gates")

"""The configuration switch identity."""
SWITCH = Identity("switch", "switch configuration")

"""The apply phases, in the order a run reports them."""
APPLY_PHASES: tuple[Identity, ...] = (PRE_APPLY, APPLY, POST_APPLY, MANUAL)

"""The standalone health phase."""
HEALTH_PHASES: tuple[Identity, ...] = (HEALTH,)

"""The apply steps outside the GC maintenance roster, in phase order.

The ten user-safe maintenance steps of :data:`nucleus_gc.steps.APPLY_GC_STEPS`
are not listed here: on POSIX they run as top-level post-apply steps of their
own, so :data:`GC` only names standalone ``nucleus gc`` there and an apply GC
failure names the step that failed. Windows apply still runs one outer ``gc``
step that reports under :data:`GC` and shells out to standalone ``nucleus gc``.
"""
APPLY_STEPS: tuple[Identity, ...] = (
    HEALTH_CHECK,
    HOST_KEYS,
    PRE_BUILD,
    FLAKE_INPUTS,
    DEVSHELL,
    LINUX_BUILDER,
    REPO_ROOT,
    SERVICE_GATES,
    SWITCH,
    REPAIR_GATES,
    POST_ACTIVATION,
    GIT_HOOKS,
    CADDY,
    JELLYFIN,
    AI,
    REPLICA_SYNC,
    VM,
    MANUAL_STEPS,
)


def identity_for(phase_id: str) -> Identity:
    """Return the apply or health phase identity whose id is ``phase_id``.

    Raises:
        KeyError: When ``phase_id`` names no apply or health phase.
    """
    for identity in (*APPLY_PHASES, *HEALTH_PHASES):
        if identity.id == phase_id:
            return identity
    raise KeyError(phase_id)
