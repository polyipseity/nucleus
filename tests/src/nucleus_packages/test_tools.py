"""Tests for running a store binary whose output an operator reads."""

import io
import sys

import pytest

from nucleus.core import process
from nucleus_packages import tools

"""Public API of this test module (empty)."""
__all__ = ()


def _completed(stdout: str = "", stderr: str = "") -> process.Completed:
    """Return a captured result with the given streams."""
    return process.Completed(argv=(), returncode=0, stdout=stdout, stderr=stderr)


def test_streamed_forwards_both_streams(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """An install's progress and its diagnostics both reach this process's own."""
    monkeypatch.setattr(
        tools.process, "run", lambda *_args, **_options: _completed("out\n", "err\n")
    )
    tools.streamed(("install",))
    captured = capsys.readouterr()
    assert captured.out == "out\n"
    assert captured.err == "err\n"


def test_streamed_replaces_output_the_console_cannot_encode(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A check mark reaches an ascii console instead of ending the install.

    WHY this console stands in for the host: a ``LANG=C`` Linux host encodes
    ascii, while the capture decoded the child as UTF-8, so the raw write raised
    one step after the install had done its work.
    """
    monkeypatch.setattr(
        tools.process,
        "run",
        lambda *_args, **_options: _completed("installed \u2713\n", "\ufffd\n"),
    )
    out_buffer = io.BytesIO()
    err_buffer = io.BytesIO()
    stdout = io.TextIOWrapper(out_buffer, encoding="ascii", newline="")
    stderr = io.TextIOWrapper(err_buffer, encoding="ascii", newline="")
    monkeypatch.setattr(tools.sys, "stdout", stdout)
    monkeypatch.setattr(tools.sys, "stderr", stderr)
    tools.streamed((sys.executable, "-c", "pass"))
    stdout.flush()
    stderr.flush()
    assert out_buffer.getvalue() == b"installed ?\n"
    assert err_buffer.getvalue() == b"?\n"
