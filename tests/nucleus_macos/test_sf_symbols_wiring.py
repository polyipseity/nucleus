"""The generated SF Symbols list is the only copy, and the skill and activation point at it.

The step is ``nucleus_macos.sf_symbols``. The list it replaced was committed to
the repository, so a stale copy, or a skill that still greps one, would send an
Automator icon lookup to names that drifted from the installed macOS.
"""

from pathlib import Path

"""Public API of this test module (empty)."""
__all__ = ()

"""The repository root, from this file's location."""
_REPO_ROOT = Path(__file__).resolve().parents[2]

"""The skill that documents the lookup."""
_SKILL = _REPO_ROOT / ".agents/skills/sf-symbols/SKILL.md"

"""The list the repository used to commit."""
_COMMITTED_LIST = _REPO_ROOT / ".agents/skills/sf-symbols/symbols.txt"

"""The macOS module that runs the activation step."""
_MACOS_MODULE = _REPO_ROOT / "src/platforms/macOS/modules/default.nix"


def test_the_skill_looks_up_the_generated_list() -> None:
    """The skill names the generated USER-root file and the step that writes it."""
    skill = _SKILL.read_text(encoding="utf-8")
    assert "Library/Application Support/nucleus/state/sf-symbols.txt" in skill
    assert "macosGenerateSfSymbols" in skill
    assert ".agents/skills/sf-symbols/symbols.txt" not in skill
    assert not _COMMITTED_LIST.exists()


def test_the_macos_module_activates_the_step() -> None:
    """The activation entry exists and invokes the ported step by module name."""
    module = _MACOS_MODULE.read_text(encoding="utf-8")
    assert "macosGenerateSfSymbols = lib.hm.dag.entryAfter" in module
    assert 'macosStep "sf_symbols"' in module
