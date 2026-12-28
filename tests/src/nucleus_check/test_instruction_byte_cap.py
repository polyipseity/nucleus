"""Pin the instruction byte cap scope, byte counting, and graded output contract."""

import subprocess
import sys
from pathlib import Path

import pytest

from nucleus_check import instruction_byte_cap
from nucleus_check.instruction_byte_cap import CapLevel

"""Public API of this test module (empty)."""
__all__ = ()

"""The repository root, from this test's location."""
_REPO_ROOT = Path(__file__).resolve().parents[3]

"""The shared validator module the check step runs, as ``python -m`` spells it."""
_MODULE = "nucleus_check.instruction_byte_cap"

"""The expected module file for the importability guard."""
_MODULE_FILE = _REPO_ROOT / "src" / "nucleus_check" / "instruction_byte_cap.py"

"""The byte count above which the result is informational."""
_INFO_ABOVE = 95_000
"""The byte count above which the result is a warning."""
_WARNING_ABOVE = 99_000
"""The hard byte limit."""
_LIMIT = 100_000


def _write(path: Path, data: bytes) -> None:
    """Write ``data`` to ``path``, creating its parents."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


def _validate(root: Path) -> subprocess.CompletedProcess[str]:
    """Run the validator against ``root`` and capture its output."""
    completed = subprocess.run(
        (sys.executable, "-m", _MODULE, str(root)),
        cwd=_REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.stderr == ""
    return completed


def test_the_validator_module_is_importable_and_exposes_the_graded_api() -> None:
    """The module lives in nucleus_check and exports the graded check API."""
    assert Path(instruction_byte_cap.__file__).resolve() == _MODULE_FILE
    assert isinstance(instruction_byte_cap.__all__, tuple)
    assert instruction_byte_cap.INFO_ABOVE == _INFO_ABOVE
    assert instruction_byte_cap.WARNING_ABOVE == _WARNING_ABOVE
    assert instruction_byte_cap.LIMIT == _LIMIT
    assert not hasattr(instruction_byte_cap, "SOFT_TARGET")
    assert callable(instruction_byte_cap.check)
    assert callable(instruction_byte_cap.main)


@pytest.mark.parametrize(
    ("total", "level", "status", "message"),
    [
        (
            _INFO_ABOVE,
            CapLevel.OK,
            0,
            f"instruction byte cap: {_INFO_ABOVE}/{_LIMIT} bytes",
        ),
        (
            _INFO_ABOVE + 1,
            CapLevel.INFO,
            0,
            (
                f"instruction byte cap: {_INFO_ABOVE + 1}/{_LIMIT} bytes "
                f"(info: above {_INFO_ABOVE})"
            ),
        ),
        (
            _WARNING_ABOVE,
            CapLevel.INFO,
            0,
            (
                f"instruction byte cap: {_WARNING_ABOVE}/{_LIMIT} bytes "
                f"(info: above {_INFO_ABOVE})"
            ),
        ),
        (
            _WARNING_ABOVE + 1,
            CapLevel.WARNING,
            0,
            (
                f"instruction byte cap: {_WARNING_ABOVE + 1}/{_LIMIT} bytes "
                f"(warning: above {_WARNING_ABOVE})"
            ),
        ),
        (
            _LIMIT,
            CapLevel.WARNING,
            0,
            (
                f"instruction byte cap: {_LIMIT}/{_LIMIT} bytes "
                f"(warning: above {_WARNING_ABOVE})"
            ),
        ),
        (
            _LIMIT + 1,
            CapLevel.ERROR,
            1,
            f"instruction byte cap: {_LIMIT + 1} bytes exceeds {_LIMIT} bytes",
        ),
    ],
)
def test_each_band_boundary_reports_its_verdict_and_exit_status(
    tmp_path: Path,
    total: int,
    level: CapLevel,
    status: int,
    message: str,
) -> None:
    """Exact boundaries select the documented band, line, and exit status."""
    _write(tmp_path / "AGENTS.md", b"a" * total)
    result = instruction_byte_cap.check(tmp_path)
    assert result.level is level
    assert result.message == message
    completed = _validate(tmp_path)
    assert completed.returncode == status
    assert completed.stdout.strip() == message


def test_a_multibyte_character_counts_as_its_utf8_bytes(tmp_path: Path) -> None:
    """One byte over the hard limit fails even when split into UTF-8 sequences."""
    _write(tmp_path / "AGENTS.md", "\u00e9".encode() * 50_000 + b"a")
    completed = _validate(tmp_path)
    assert completed.returncode == 1
    assert completed.stdout.strip() == (
        f"instruction byte cap: {_LIMIT + 1} bytes exceeds {_LIMIT} bytes"
    )


def test_the_sum_is_the_combined_agents_and_instruction_bytes(tmp_path: Path) -> None:
    """The validator sums every in-scope file in the counting band."""
    _write(tmp_path / "AGENTS.md", b"a" * 50_000)
    _write(tmp_path / ".agents" / "instructions" / "a.instructions.md", b"b" * 45_001)
    result = instruction_byte_cap.check(tmp_path)
    assert result.level is CapLevel.INFO
    assert result.message == (
        f"instruction byte cap: {_INFO_ABOVE + 1}/{_LIMIT} bytes "
        f"(info: above {_INFO_ABOVE})"
    )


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


def test_a_missing_agents_file_is_an_error_and_names_it(tmp_path: Path) -> None:
    """AGENTS.md stays required even when the instructions directory exists."""
    _write(tmp_path / ".agents" / "instructions" / "a.instructions.md", b"a" * 10)
    result = instruction_byte_cap.check(tmp_path)
    assert result.level is CapLevel.ERROR
    assert result.message == (
        f"instruction byte cap: missing files: {tmp_path / 'AGENTS.md'}"
    )
    completed = _validate(tmp_path)
    assert completed.returncode == 1
    assert completed.stdout.strip() == result.message


def test_an_absent_instructions_directory_counts_only_agents(tmp_path: Path) -> None:
    """Without .agents/instructions/ the cap still succeeds over AGENTS.md alone."""
    _write(tmp_path / "AGENTS.md", b"a" * 123)
    completed = _validate(tmp_path)
    assert completed.returncode == 0
    assert completed.stdout.strip() == f"instruction byte cap: 123/{_LIMIT} bytes"


def test_the_repository_instructions_stay_within_the_info_threshold() -> None:
    """The committed instruction set stays at or below 95,000 bytes."""
    result = instruction_byte_cap.check(_REPO_ROOT)
    assert result.level is CapLevel.OK, result.message
    total = int(result.message.removeprefix("instruction byte cap: ").split("/")[0])
    assert total <= _INFO_ABOVE
