"""Tests for running a store binary whose output an operator reads."""

import sys
import threading
import time
from pathlib import Path

import pytest

from nucleus import Invocation
from nucleus_packages import locks, main

"""Public API of this test module (empty)."""
__all__ = ()


def _invoke(argv: tuple[str, ...]) -> int:
    """Run the package dispatcher over ``argv`` as a top-level invocation."""
    return main(Invocation("packages", argv, frozenset(), {}))


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="the child is a POSIX shell-script fake, which Windows cannot run",
)
def test_package_tools_stream_installs(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A package tool child announces its label, streams both streams, and returns."""
    ready = tmp_path / "ready"
    gate = tmp_path / "gate"
    binary = tmp_path / "rustup"
    binary.write_text(
        "#!/bin/sh\n"
        'if [ "$*" = "toolchain list" ]; then printf "stable\\n"; exit 0; fi\n'
        'printf "install-marker\\n"\n'
        f': > "{ready}"\n'
        f'while [ ! -f "{gate}" ]; do sleep 0.02; done\n'
        'printf "install-error\\n" >&2\n'
        "exit 0\n",
        encoding="utf-8",
    )
    binary.chmod(0o755)
    monkeypatch.setattr(locks, "discover", lambda: locks.Paths(None, None, None, None))
    monkeypatch.setenv("NUCLEUS_TEST_SECRET", "must-not-appear")
    result: list[int] = []

    def invoke() -> None:
        """Run the package invocation and record its status."""
        result.append(_invoke(("init-rustup", str(binary))))

    thread = threading.Thread(target=invoke)
    thread.start()
    output = ""
    error = ""
    deadline = time.monotonic() + 5
    try:
        while time.monotonic() < deadline:
            captured = capsys.readouterr()
            output += captured.out
            error += captured.err
            if ready.exists() and "install-marker" in output:
                break
            time.sleep(0.02)
        assert thread.is_alive()
        assert ready.exists()
        assert "install-marker" in output
        assert "rustup: running" in error
        gate.write_text("release", encoding="utf-8")
    finally:
        if thread.is_alive():
            gate.write_text("release", encoding="utf-8")
        thread.join(timeout=5)
    captured = capsys.readouterr()
    output += captured.out
    error += captured.err
    assert not thread.is_alive()
    assert result == [0]
    assert "rustup: install-marker" in output
    assert "rustup: install-error" in error
    assert "must-not-appear" not in output
    assert "must-not-appear" not in error
