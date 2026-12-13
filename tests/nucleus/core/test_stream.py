"""Tests for the two child runners: streaming and teeing."""

import io
import os
import sys
from pathlib import Path
from typing import NoReturn

import pytest

from nucleus.core import stream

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
        notice=lambda line: None,
    )
    assert seen.read_text(encoding="utf-8") == "seen\n"


def test_forward_hands_an_expired_deadline_to_its_reporter() -> None:
    """The deadline stops the child and reports the seconds the caller bounded."""
    reported: list[int] = []

    def expired(seconds: int) -> NoReturn:
        """Record the deadline and end the run the way a command would."""
        reported.append(seconds)
        raise SystemExit(124)

    with pytest.raises(SystemExit) as raised:
        stream.forward(
            (sys.executable, "-c", "import time; time.sleep(30)"),
            deadline=1,
            interval=1,
            expired=expired,
        )
    assert raised.value.code == 124
    assert reported == [1]


def test_forward_refuses_a_deadline_without_a_reporter() -> None:
    """A bounded child with nobody to report the verdict is a caller bug."""
    with pytest.raises(ValueError, match="expiry reporter"):
        stream.forward((sys.executable, "-c", "pass"), deadline=1)


def test_forward_refuses_a_marker_without_a_reporter(tmp_path: Path) -> None:
    """A heartbeat nobody prints would hide the lock wait it exists to show."""
    with pytest.raises(ValueError, match="notice reporter"):
        stream.forward(
            (sys.executable, "-c", "pass"),
            marker="lock",
            seen=tmp_path / "seen",
        )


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


def test_forward_text_replaces_what_the_console_cannot_encode() -> None:
    """A check mark and a substituted byte reach an ascii console as text.

    WHY this console stands in for the host: a ``LANG=C`` Linux host and a
    Windows code page both encode as something a UTF-8 child's output may not
    fit, and the raw write raised after the child had done its work.
    """
    buffer = io.BytesIO()
    console = io.TextIOWrapper(buffer, encoding="ascii", newline="")
    stream.forward_text(console, "Pester 5.7.1 \u2713\n\ufffd\n")
    console.flush()
    assert buffer.getvalue() == b"Pester 5.7.1 ?\n?\n"


def test_forward_text_leaves_a_sink_without_an_encoding_alone() -> None:
    """An in-memory sink records the text as text, with nothing to narrow."""
    sink = io.StringIO()
    stream.forward_text(sink, "\u2713\n")
    assert sink.getvalue() == "\u2713\n"


def test_tee_keeps_a_character_the_terminal_cannot_show(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The log keeps the child's bytes while an ascii terminal replaces the glyph.

    WHY the child's own stdio encoding: this process reads the child as UTF-8,
    but the child picks the encoding of its own stdout from the host, which is
    the ANSI code page when that stdout is a pipe. On Windows cp1252 has no
    U+2713, so the child died inside its own ``print`` and the forwarding this
    test names never ran. The variable is the documented override for the
    standard streams, so the child prints the same character on every host.
    """
    log = tmp_path / "apply.log"
    buffer = io.BytesIO()
    console = io.TextIOWrapper(buffer, encoding="ascii", newline="")
    monkeypatch.setattr(stream.sys, "stdout", console)
    env = dict(os.environ, PYTHONIOENCODING="utf-8")
    status = stream.tee(
        (sys.executable, "-c", "print('done \u2713', flush=True)"), log=log, env=env
    )
    console.flush()
    assert status == 0
    assert log.read_text(encoding="utf-8") == "done \u2713\n"
    assert buffer.getvalue() == b"done ?\n"
