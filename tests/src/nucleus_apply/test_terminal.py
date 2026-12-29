"""Tests for the terminal-context activation runner."""

import io
import sys
import threading
import time
from collections.abc import Sequence
from pathlib import Path

import pytest

from nucleus.core import process, stream
from nucleus_apply import terminal

"""Public API of this test module (empty)."""
__all__ = ()


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="the phase feeds each line to bash, which this host does not have",
)
def test_terminal_run_forwards_child_output(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A manifest command's line reaches the console while the child is still running."""
    gate = tmp_path / "release"
    manifest = tmp_path / "terminal-activations.list"
    line = (
        "printf 'terminal-token\\n'; "
        f"while [ ! -e '{gate.as_posix()}' ]; do sleep 0.02; done"
    )
    manifest.write_text(f"{line}\n", encoding="utf-8")
    out = io.StringIO()
    err = io.StringIO()
    original = stream.run

    def live(
        argv: Sequence[str],
        *,
        display: stream.Display,
        label: str,
        check: bool = False,
        **options: object,
    ) -> process.Completed:
        """Run the real live child while capturing its forwarded output."""
        del options
        return original(
            argv,
            display=display,
            label=label,
            check=check,
            out=out,
            err=err,
        )

    monkeypatch.setattr(terminal.stream, "run", live)
    runner = threading.Thread(target=terminal.run, args=(tmp_path,))
    runner.start()
    try:
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            if "terminal-activations: terminal-token\n" in out.getvalue():
                break
            time.sleep(0.01)
        assert "terminal-activations: terminal-token\n" in out.getvalue()
        assert runner.is_alive()
        gate.write_text("release", encoding="utf-8")
    finally:
        if runner.is_alive():
            gate.write_text("release", encoding="utf-8")
        runner.join(timeout=5)
    assert not runner.is_alive()
    assert not manifest.exists()
    captured = capsys.readouterr()
    assert "terminal-activations: 1 terminal-context activation(s)\n" in captured.out
    assert "running" not in captured.out
