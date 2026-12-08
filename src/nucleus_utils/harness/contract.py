"""The decision document the harness hooks speak.

One shape, defined once: the approval resolver prints it, the call filter renders
it, and ``src/scripts/notify/harness/decision-contract.schema.json`` is its
authority. Keeping it out of either module lets each import the other's entry
point without a cycle.
"""

from dataclasses import dataclass, field

from nucleus.core.jsonio import JSON

"""Public API of this module."""
__all__ = ("Decision", "TIMEOUTS")

"""The approval bounds the schema declares, which the document always reports."""
TIMEOUTS = {"hermes": 300, "prompt": 600}


@dataclass(frozen=True)
class Decision:
    """One typed decision, in the shape the wire contract defines."""

    decision: str
    reason: str
    source: str = "none"
    timed_out_sources: tuple[str, ...] = field(default_factory=tuple)

    def document(self) -> dict[str, JSON]:
        """Return the typed document the contract carries."""
        return {
            "version": 1,
            "decision": self.decision,
            "reason": self.reason,
            "source": self.source,
            "timeouts": dict(TIMEOUTS),
            "timedOutSources": list(self.timed_out_sources),
        }
