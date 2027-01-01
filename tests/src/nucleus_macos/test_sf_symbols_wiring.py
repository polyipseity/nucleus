"""The generated SF Symbols list is the only copy, and the skill and activation point at it.

The step is ``nucleus_macos.sf_symbols``. The skill reads the generated
USER-root list, so every Automator icon lookup matches the installed macOS.
"""

from pathlib import Path

import pytest

from nucleus.core import process
from nucleus_macos import _support, sf_symbols

"""Public API of this test module (empty)."""
__all__ = ()

"""The repository root, from this file's location."""
_REPO_ROOT = Path(__file__).resolve().parents[3]

"""The skill that documents the lookup."""
_SKILL = _REPO_ROOT / ".agents/skills/sf-symbols/SKILL.md"

"""The static list path the repository does not ship."""
_STATIC_LIST = _REPO_ROOT / ".agents/skills/sf-symbols/symbols.txt"

"""The macOS module that runs the activation step."""
_MACOS_MODULE = _REPO_ROOT / "src/nucleus_macos/platform/default.nix"


def test_the_skill_looks_up_the_generated_list() -> None:
    """The skill names the generated USER-root file and the step that writes it."""
    skill = _SKILL.read_text(encoding="utf-8")
    assert "Library/Application Support/nucleus/state/sf-symbols.txt" in skill
    assert "macosGenerateSfSymbols" in skill
    assert ".agents/skills/sf-symbols/symbols.txt" not in skill
    assert not _STATIC_LIST.exists()


def test_the_macos_module_activates_the_step() -> None:
    """The activation entry exists and invokes the step by module name."""
    module = _MACOS_MODULE.read_text(encoding="utf-8")
    assert "macosGenerateSfSymbols = lib.hm.dag.entryAfter" in module
    assert 'macosStep "sf_symbols"' in module


def test_sf_symbols_captures_the_symbol_listing(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The plutil listing is captured, so no symbol name reaches the log."""
    monkeypatch.setenv("NUCLEUS_USER_ROOT", str(tmp_path))
    captured: list[tuple[str, ...]] = []

    def fake_capture(
        argv: tuple[str, ...], *, label: str | None = None
    ) -> process.Completed:
        """Record one captured probe and answer a symbol."""
        del label
        captured.append(tuple(argv))
        return process.Completed(tuple(argv), 0, "0.circle\nzzz\n", "")

    def fake_run(argv: tuple[str, ...], **_: object) -> process.Completed:
        """Refuse a streamed listing."""
        raise AssertionError(f"listing must be captured, not streamed: {argv}")

    monkeypatch.setattr(_support, "capture", fake_capture)
    monkeypatch.setattr(_support, "run", fake_run)

    assert sf_symbols.run(("plutil", "grep", "sort", "cmp")) == 0
    assert len(captured) == 2
    assert (tmp_path / "state/sf-symbols.txt").read_text(
        encoding="utf-8"
    ) == "0.circle\nzzz\n"
    assert capsys.readouterr().out == ""
