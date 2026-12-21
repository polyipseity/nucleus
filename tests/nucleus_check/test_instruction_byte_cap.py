"""Pin the instruction byte cap scope, byte counting, and output contract."""

import subprocess
import sys
from pathlib import Path

import pytest

from nucleus_check import instruction_byte_cap

"""Public API of this test module (empty)."""
__all__ = ()

"""The repository root, from this test's location."""
_REPO_ROOT = Path(__file__).resolve().parents[2]

"""The shared validator module the check step runs, as ``python -m`` spells it."""
_MODULE = "nucleus_check.instruction_byte_cap"

"""The expected module file for the importability guard."""
_MODULE_FILE = _REPO_ROOT / "src" / "nucleus_check" / "instruction_byte_cap.py"

"""The hard limit the validator enforces."""
_LIMIT = 100_000

"""The soft target the validator documents without enforcing."""
_SOFT_TARGET = 95_000


def _write(path: Path, data: bytes) -> None:
    """Write ``data`` to ``path``, creating its parents."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


def _validate(root: Path) -> subprocess.CompletedProcess[str]:
    """Run the validator against ``root`` and capture its output."""
    return subprocess.run(
        (sys.executable, "-m", _MODULE, str(root)),
        cwd=_REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )


def test_the_validator_module_is_importable_and_exposes_check() -> None:
    """The module lives in nucleus_check and exports the callable check API."""
    assert Path(instruction_byte_cap.__file__).resolve() == _MODULE_FILE
    assert isinstance(instruction_byte_cap.__all__, tuple)
    assert instruction_byte_cap.LIMIT == _LIMIT
    assert instruction_byte_cap.SOFT_TARGET == _SOFT_TARGET
    assert callable(instruction_byte_cap.check)
    assert callable(instruction_byte_cap.main)


def test_exactly_the_hard_limit_passes(tmp_path: Path) -> None:
    """A total of exactly 100,000 bytes is allowed."""
    _write(tmp_path / "AGENTS.md", b"a" * 50_000)
    _write(tmp_path / ".agents" / "instructions" / "a.instructions.md", b"b" * 50_000)
    completed = _validate(tmp_path)
    assert completed.returncode == 0
    assert completed.stdout.strip() == f"instruction byte cap: {_LIMIT}/{_LIMIT} bytes"


def test_one_byte_over_the_hard_limit_fails(tmp_path: Path) -> None:
    """A multibyte character counts as its UTF-8 bytes, so 100,001 bytes fails."""
    _write(tmp_path / "AGENTS.md", "\u00e9".encode() * 50_000 + b"a")
    completed = _validate(tmp_path)
    assert completed.returncode == 1
    assert completed.stdout.strip() == (
        f"instruction byte cap: {_LIMIT + 1} bytes exceeds {_LIMIT} bytes"
    )


@pytest.mark.parametrize("total", [_SOFT_TARGET, _SOFT_TARGET + 1_000])
def test_the_soft_target_is_guidance_only(tmp_path: Path, total: int) -> None:
    """Totals at and above 95,000 bytes still pass with the normal success line."""
    _write(tmp_path / "AGENTS.md", b"a" * total)
    completed = _validate(tmp_path)
    assert completed.returncode == 0
    assert completed.stdout.strip() == f"instruction byte cap: {total}/{_LIMIT} bytes"


def test_only_agents_and_direct_regular_instructions_count(tmp_path: Path) -> None:
    """Nested, skills, prompts, and user trees are outside the cap."""
    _write(tmp_path / "AGENTS.md", b"a" * 100)
    instructions = tmp_path / ".agents" / "instructions"
    _write(instructions / "policy.instructions.md", b"b" * 200)
    _write(instructions / "notes.txt", b"c" * 300)
    oversized = b"x" * (_LIMIT + 1)
    _write(instructions / "sub" / "nested.instructions.md", oversized)
    _write(tmp_path / ".agents" / "skills" / "s" / "SKILL.md", oversized)
    _write(tmp_path / ".agents" / "prompts" / "p.prompt.md", oversized)
    _write(tmp_path / "src" / "users" / "default" / "u.instructions.md", oversized)
    completed = _validate(tmp_path)
    assert completed.returncode == 0
    assert completed.stdout.strip() == f"instruction byte cap: 600/{_LIMIT} bytes"


def test_a_symlinked_instruction_file_does_not_count(tmp_path: Path) -> None:
    """A symlink directly under .agents/instructions/ is not a regular file."""
    _write(tmp_path / "AGENTS.md", b"a" * 100)
    instructions = tmp_path / ".agents" / "instructions"
    instructions.mkdir(parents=True)
    _write(instructions / "policy.instructions.md", b"b" * 200)
    target = tmp_path / "huge.instructions.md"
    _write(target, b"x" * (_LIMIT + 1))
    link = instructions / "linked.instructions.md"
    try:
        link.symlink_to(target)
    except OSError, NotImplementedError:
        pytest.skip("symlink creation is unavailable on this platform")
    completed = _validate(tmp_path)
    assert completed.returncode == 0
    assert completed.stdout.strip() == f"instruction byte cap: 300/{_LIMIT} bytes"


def test_a_missing_agents_file_fails_and_names_it(tmp_path: Path) -> None:
    """AGENTS.md stays required even when the instructions directory exists."""
    _write(tmp_path / ".agents" / "instructions" / "a.instructions.md", b"a" * 10)
    completed = _validate(tmp_path)
    assert completed.returncode == 1
    assert completed.stdout.strip() == (
        f"instruction byte cap: missing files: {tmp_path / 'AGENTS.md'}"
    )


def test_an_absent_instructions_directory_counts_only_agents(tmp_path: Path) -> None:
    """Without .agents/instructions/ the cap still succeeds over AGENTS.md alone."""
    _write(tmp_path / "AGENTS.md", b"a" * 123)
    completed = _validate(tmp_path)
    assert completed.returncode == 0
    assert completed.stdout.strip() == f"instruction byte cap: 123/{_LIMIT} bytes"
