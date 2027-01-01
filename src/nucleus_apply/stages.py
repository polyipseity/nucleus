"""The identities every ``nucleus apply`` stage and step prints in the console and log."""

from collections.abc import Mapping
from types import MappingProxyType

from nucleus.core.identity import Identity

"""Public API of this module."""
__all__ = (
    "ACTIVATION",
    "AI",
    "APPLY_HISTORY",
    "APPLY_STAGES",
    "CADDY_TRUST",
    "DEVSHELL",
    "FLAKE_INPUTS",
    "GC",
    "HEALTH",
    "HEALTH_STAGES",
    "JELLYFIN",
    "MANUAL",
    "MENU_BAR",
    "POST_ACTIVATION_USER_JOBS",
    "POST_APPLY",
    "POST_APPLY_FAILURE_NAMES",
    "PREFLIGHT",
    "PRE_BUILD",
    "REBUILD",
    "REPLICA_SYNC",
    "SOPS",
    "SVC",
    "VM",
    "identity_for",
)

"""The activation hook identity."""
ACTIVATION = Identity("activation", "activation")

"""The model sync identity."""
AI = Identity("ai", "ai")

"""The apply history record identity."""
APPLY_HISTORY = Identity("apply-history", "apply history")

"""The host CA trust identity."""
CADDY_TRUST = Identity("caddy-trust", "caddy trust")

"""The devShell pin identity."""
DEVSHELL = Identity("devshell", "devshell")

"""The flake inputs pin identity."""
FLAKE_INPUTS = Identity("flake-inputs", "flake inputs")

"""The garbage collection identity."""
GC = Identity("gc", "gc")

"""The standalone health check identity."""
HEALTH = Identity("health", "health")

"""The Jellyfin sync identity."""
JELLYFIN = Identity("jellyfin", "jellyfin")

"""The host manual identity."""
MANUAL = Identity("manual", "manual")

"""The menu bar integration identity."""
MENU_BAR = Identity("menu-bar", "menu bar")

"""The post-apply identity."""
POST_APPLY = Identity("post-apply", "post-apply")

"""The post-activation user jobs identity."""
POST_ACTIVATION_USER_JOBS = Identity(
    "post-activation-user-jobs", "post-activation user jobs"
)

"""The pre-build identity."""
PRE_BUILD = Identity("pre-build", "pre-build")

"""The pre-flight identity."""
PREFLIGHT = Identity("preflight", "preflight")

"""The rebuild identity."""
REBUILD = Identity("rebuild", "rebuild")

"""The replica sync identity."""
REPLICA_SYNC = Identity("replica-sync", "replica sync")

"""The SOPS decryption identity."""
SOPS = Identity("sops", "sops")

"""The service integration identity."""
SVC = Identity("svc", "svc")

"""The VM management identity."""
VM = Identity("vm", "vm")

"""The apply stages, in the order a run reports them."""
APPLY_STAGES: tuple[Identity, ...] = (PREFLIGHT, REBUILD, POST_APPLY)

"""The standalone health stage."""
HEALTH_STAGES: tuple[Identity, ...] = (HEALTH,)

"""The display name of each post-apply failure id a step records."""
POST_APPLY_FAILURE_NAMES: Mapping[str, str] = MappingProxyType(
    {
        f"{JELLYFIN.id}-sync": JELLYFIN.name,
        f"{AI.id}-sync": AI.name,
        REPLICA_SYNC.id: REPLICA_SYNC.name,
        VM.id: VM.name,
        GC.id: GC.name,
    }
)


def identity_for(stage_id: str) -> Identity:
    """Return the apply stage identity whose id is ``stage_id``.

    Raises:
        KeyError: When ``stage_id`` names no apply or health stage.
    """
    for identity in (*APPLY_STAGES, *HEALTH_STAGES):
        if identity.id == stage_id:
            return identity
    raise KeyError(stage_id)
