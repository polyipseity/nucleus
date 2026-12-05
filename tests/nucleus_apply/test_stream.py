"""Tests for the two child runners the apply uses: streaming and teeing."""

import sys
from pathlib import Path

import pytest

from nucleus_apply import stream
from nucleus_apply.console import ApplyError

"""Public API of this test module (empty)."""
__all__ = ()


def test_forward_returns_the_child_status(tmp_path: Path) -> None:
    """A child that fails reports its own status rather than raising."""
    completed = stream.forward((sys.executable, "-c", "import sys; sys.exit(3)"))
    assert completed.returncode == 3


def test_forward_keeps_a_copy_of_stderr(tmp_path: Path) -> None:
    """Forwarded stderr is also returned, so a caller can test its signature."""
    completed = stream.forward(
        (sys.executable, "-c", "import sys; sys.stderr.write('a\\nb\\n')")
    )
    assert completed.stderr == "a\nb\n"


def test_forward_fills_the_seen_marker(tmp_path: Path) -> None:
    """A stderr line carrying the marker fills the marker file."""
    seen = tmp_path / "seen"
    stream.forward(
        (
            sys.executable,
            "-c",
            "import sys; sys.stderr.write('waiting for the big garbage collector lock\\n')",
        ),
        marker="waiting for the big garbage collector lock",
        seen=seen,
    )
    assert seen.read_text(encoding="utf-8") == "seen\n"


def test_forward_reports_an_expired_deadline_as_124(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The deadline ends the child with the shell's 124 and one error line."""
    with pytest.raises(ApplyError) as raised:
        stream.forward(
            (sys.executable, "-c", "import time; time.sleep(30)"),
            deadline=1,
            interval=1,
        )
    assert raised.value.code == 124
    assert "store lock wait exceeded 1s" in capsys.readouterr().err


def test_tee_writes_the_same_bytes_to_the_log_and_the_terminal(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Both streams reach the log in the order the terminal printed them."""
    log = tmp_path / "nested" / "apply.log"
    status = stream.tee(
        (
            sys.executable,
            "-c",
            "import sys; print('out', flush=True); sys.stderr.write('err\\n')",
        ),
        log=log,
    )
    assert status == 0
    assert capsys.readouterr().out == "out\nerr\n"
    assert log.read_text(encoding="utf-8") == "out\nerr\n"
