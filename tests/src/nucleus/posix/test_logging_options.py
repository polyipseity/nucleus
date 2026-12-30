"""Tests that the shared POSIX logging module declares only options something reads.

``src/nucleus/posix/logging.nix`` carried ``rotation.maxSize``, ``rotation.maxFiles``
and ``rotation.compress`` while no Nix expression consumed any of them: the runtime
reads those three from ``src/nucleus_svc/services.schema.json``, so the options were
a second, disagreeing copy of the same defaults (10,000,000 against the schema's
1,000,000) that nothing could ever correct.
"""

from pathlib import Path

"""Public API of this test module (empty)."""
__all__ = ()

"""The checkout this test file belongs to."""
_REPOSITORY = Path(__file__).resolve().parents[4]

"""The shared POSIX logging module the hosts import."""
_MODULE = _REPOSITORY / "src" / "nucleus" / "posix" / "logging.nix"

"""The rotation options no Nix expression reads, so the schema is their only source."""
_UNREAD = ("compress", "maxFiles", "maxSize")


def test_the_rotation_options_nothing_reads_are_gone() -> None:
    """A rotation default nothing consumes is not declared beside the schema that ships it."""
    text = _MODULE.read_text(encoding="utf-8")
    declared = [name for name in _UNREAD if f"{name} = mkOption" in text]
    assert declared == [], (
        f"src/nucleus/posix/logging.nix still declares the rotation option(s)"
        f" {declared}, which no Nix expression reads"
    )
