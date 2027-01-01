"""The identities every ``nucleus apply`` phase and step prints in the console and log."""

from collections.abc import Mapping
from types import MappingProxyType

from nucleus.core.identity import GIT_HOOKS, Identity

"""Public API of this module."""
__all__ = (
    "ACTIVATION",
    "AI",
    "APPLY",
    "APPLY_HISTORY",
    "APPLY_PHASES",
    "APPLY_STEPS",
    "CADDY_TRUST",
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
    "MENU_BAR",
    "POST_ACTIVATION",
    "POST_APPLY",
    "POST_APPLY_FAILURE_NAMES",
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

"""The model sync identity."""
AI = Identity("ai", "ai")

"""The configuration switch phase."""
APPLY = Identity("apply", "apply")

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

"""The apply-time health check identity."""
HEALTH_CHECK = Identity("health-check", "health check")

"""The host keys identity."""
HOST_KEYS = Identity("host-keys", "host keys")

"""The Jellyfin sync identity."""
JELLYFIN = Identity("jellyfin", "jellyfin")

"""The Linux builder identity."""
LINUX_BUILDER = Identity("linux-builder", "linux builder")

"""The host manual identity."""
MANUAL = Identity("manual", "manual")

"""The menu bar integration identity."""
MENU_BAR = Identity("menu-bar", "menu bar")

"""The post-activation jobs identity."""
POST_ACTIVATION = Identity("post-activation", "post-activation jobs")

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

"""The SOPS decryption identity."""
SOPS = Identity("sops", "sops")

"""The service integration identity."""
SVC = Identity("svc", "svc")

"""The configuration switch identity."""
SWITCH = Identity("switch", "switch configuration")

"""The VM management identity."""
VM = Identity("vm", "vm")

"""The apply phases, in the order a run reports them."""
APPLY_PHASES: tuple[Identity, ...] = (PRE_APPLY, APPLY, POST_APPLY, MANUAL)

"""The standalone health phase."""
HEALTH_PHASES: tuple[Identity, ...] = (HEALTH,)

"""The apply steps, in the order their phases run them."""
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
    CADDY_TRUST,
    JELLYFIN,
    AI,
    REPLICA_SYNC,
    VM,
    GC,
)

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


def identity_for(phase_id: str) -> Identity:
    """Return the apply or health phase identity whose id is ``phase_id``.

    Raises:
        KeyError: When ``phase_id`` names no apply or health phase.
    """
    for identity in (*APPLY_PHASES, *HEALTH_PHASES):
        if identity.id == phase_id:
            return identity
    raise KeyError(phase_id)
