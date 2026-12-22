"""Tests for the temporary nixpkgs override mechanism (nixpkgs-next).

Covers the override marker rules, documentation, and wiring checks.
"""

import re

from tests.scripts_support import REPO_ROOT

"""Public API of this test module (empty)."""
__all__ = ()

"""The temporary nixpkgs overrides module."""
_OVERRIDES = REPO_ROOT / "src/nucleus_packages/nixpkgs-overrides.nix"

"""The instructions that document the override mechanism."""
_INSTRUCTION = REPO_ROOT / ".agents/instructions/nixpkgs-overrides.instructions.md"

"""The repository entry-point guidance."""
_AGENTS = REPO_ROOT / "AGENTS.md"

"""The flake that imports the overrides module."""
_FLAKE = REPO_ROOT / "src/flake.nix"

"""A fixture overlay whose nested let binding needs no marker block."""
_NESTED_LET_FIXTURE = """{ ... }:
{
  overlay = _final: prev: {
    # TEMPORARY: fixture entry.
    # REMOVE WHEN: never, this is only a fixture.
    # WHY: prove that a nested binding needs no marker block.
    pkg =
      let
        nextPkgs = nixpkgsNext.legacyPackages.${prev.stdenv.hostPlatform.system};
      in
      nextPkgs.callPackage ./pkg.nix { };
  };
}
"""

"""A fixture overlay with one unmarked four-space entry."""
_UNMARKED_FIXTURE = """{ ... }:
{
  overlay = _final: prev: {
    litellm = prev.callPackage ./litellm.nix { };
  };
}
"""


def _overlay_entry_without_markers(text: str) -> str:
    """Return the first overlay entry missing TEMPORARY, REMOVE WHEN, or WHY.

    An entry is a package assignment at four spaces, the first level inside the
    overlay attrset. Deeper bindings, such as a local ``let`` inside a recipe,
    are not entries and carry no marker requirement. An empty overlay is valid.
    """
    in_overlay = False
    markers = ""
    for line in text.splitlines():
        if "overlay = " in line:
            in_overlay = True
            markers = ""
            continue
        if not in_overlay:
            continue
        if re.match(r"^  \};\s*$", line):
            break
        if "# TEMPORARY" in line:
            markers += "T"
        if "# REMOVE WHEN" in line:
            markers += "R"
        if "# WHY" in line:
            markers += "W"
        if re.match(r"^    [A-Za-z0-9._+-]+\s*=", line):
            if not all(marker in markers for marker in "TRW"):
                return line
            markers = ""
    return ""


def test_nixpkgs_overrides_nix_exists() -> None:
    """The overrides module is present."""
    assert _OVERRIDES.is_file(), f"missing {_OVERRIDES}"


def test_the_overrides_header_records_mechanism_discovery_and_removal() -> None:
    """The module keeps the mechanism, discovery, and removal header."""
    text = _OVERRIDES.read_text(encoding="utf-8")
    required = (
        "TEMPORARY nixpkgs overrides",
        "nixpkgs-next",
        "nixpkgs-overrides.instructions.md",
        "Build and validation",
        "stay in the tree even when empty",
    )
    assert all(phrase in text for phrase in required), (
        "missing required discovery or removal text"
    )


def test_src_flake_imports_the_nixpkgs_overrides_module() -> None:
    """The flake references the overrides module."""
    assert "nixpkgs-overrides.nix" in _FLAKE.read_text(encoding="utf-8"), (
        "not referenced from src/flake.nix"
    )


def test_all_discovery_points_reference_nixpkgs_overrides() -> None:
    """Instruction, AGENTS guidance, flake, and module all point at the mechanism."""
    assert _INSTRUCTION.is_file()
    assert _AGENTS.is_file()
    assert "nixpkgs-overrides.instructions.md" in _AGENTS.read_text(encoding="utf-8")
    assert "nixpkgs-overrides" in _FLAKE.read_text(encoding="utf-8")
    assert "nixpkgs-overrides" in _OVERRIDES.read_text(encoding="utf-8")


def test_every_override_entry_has_required_markers() -> None:
    """Each real four-space overlay entry carries TEMPORARY, REMOVE WHEN, and WHY."""
    entry_line = _overlay_entry_without_markers(_OVERRIDES.read_text(encoding="utf-8"))
    assert entry_line == "", f"missing required markers near: {entry_line}"


def test_nested_let_bindings_are_not_override_entries() -> None:
    """A deeper let binding inside an entry needs no marker block."""
    entry_line = _overlay_entry_without_markers(_NESTED_LET_FIXTURE)
    assert entry_line == "", f"nested binding flagged: {entry_line}"


def test_unmarked_four_space_entry_is_detected() -> None:
    """The marker check reports the exact unmarked entry line."""
    entry_line = _overlay_entry_without_markers(_UNMARKED_FIXTURE)
    assert entry_line == "    litellm = prev.callPackage ./litellm.nix { };", (
        f"got: {entry_line}"
    )
