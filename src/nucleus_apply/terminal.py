"""The terminal-context activations the Home Manager module leaves for the apply.

A TCC-sensitive activation cannot run inside the Nix build or the activation
environment, so ``terminal-activations.nix`` writes the commands to
``<USER root>/terminal-activations.list`` and this phase runs them from the
operator's terminal, then removes the list so a stale command never re-runs.
"""

from pathlib import Path

from nucleus.core import stream
from nucleus_apply import console

"""Public API of this module."""
__all__ = ("run",)

"""The label every line carries."""
_LABEL = "terminal-activations"


def run(
    user_root: Path,
    *,
    report: stream.Report | None = None,
    stage: str = "post-apply",
) -> None:
    """Run every pending command from the manifest, then delete it."""
    manifest = user_root / "terminal-activations.list"
    if not manifest.is_file():
        return
    lines = manifest.read_text(encoding="utf-8").splitlines()
    pending = [line for line in lines if line and not line.startswith("#")]
    if not pending:
        manifest.unlink()
        return
    console.say(
        f"running {len(pending)} terminal-context activation(s)...", label=_LABEL
    )
    for line in lines:
        if not line or line.startswith("#"):
            continue
        console.say(line, label=_LABEL)
        completed = stream.run(
            ("bash", "-c", line),
            display=stream.Display.LIVE,
            label=_LABEL,
            check=False,
            report=report,
            stage=stage,
        )
        if not completed.ok:
            console.warn("command exited with error (continuing)", label=_LABEL)
    manifest.unlink()
