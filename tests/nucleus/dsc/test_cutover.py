"""Repository guards for the DSC v3 apply cutover."""

import pathlib
import re

"""Public API of this module."""
__all__: tuple[str, ...] = ()

"""The repository root, three directories above this test module."""
_ROOT = pathlib.Path(__file__).resolve().parents[3]

"""The instruction that teaches DSC v3 authoring."""
_INSTRUCTION = _ROOT / ".agents" / "instructions" / "winget-dsc.instructions.md"

"""The removed command, matched as a phrase or as a two-token argv pair."""
_WINGET_CONFIGURE = re.compile(
    r"winget\s+configure|[\"']winget[\"']\s*,\s*[\"']configure[\"']"
)

"""The suffixes that hold live code, documentation excluded."""
_CODE_SUFFIXES = frozenset({".nix", ".ps1", ".psm1", ".py", ".sh"})


def test_no_live_code_calls_winget_configure() -> None:
    """The v0.2 apply path is deleted from every live source tree."""
    hits: list[str] = []
    for base in (_ROOT / "src", _ROOT / "scripts"):
        for path in sorted(base.rglob("*")):
            if path.suffix not in _CODE_SUFFIXES or not path.is_file():
                continue
            if _WINGET_CONFIGURE.search(path.read_text(encoding="utf-8")):
                hits.append(path.relative_to(_ROOT).as_posix())
    assert hits == []


def test_the_instruction_teaches_the_v3_engine() -> None:
    """The rewritten instruction names the v3 shape, driver, and pin."""
    text = _INSTRUCTION.read_text(encoding="utf-8")
    assert "https://aka.ms/dsc/schemas/v3/bundled/config/document.json" in text
    assert "src/nucleus/dsc/engine.py" in text
    assert "Microsoft.DSC" in text
    assert "3.3.0" in text
    assert re.search(r"never carries a v0\.2 key", text)
    assert "winget configure" not in text
