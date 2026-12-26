"""Behaviour of the recoverable log deletion transport."""

import shlex
import sys
import threading
import time
from pathlib import Path

import pytest

from nucleus.core import process, stream
from nucleus_logs import deletion

"""Public API of this test module (empty)."""
__all__ = ()

"""The real removal function, before the suite's recording fixture replaces it."""
_ORIGINAL_REMOVE = deletion.remove


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="the deletion transport stub is a POSIX shell script",
)
def test_log_deletion_streams_large_removal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A large deletion announces and streams its lines before completion."""
    stub = tmp_path / "safe-rm"
    ready = tmp_path / "removal.ready"
    gate = tmp_path / "removal.gate"
    stub.write_text(
        "#!/bin/sh\n"
        "printf 'removal-start\\n'\n"
        f"printf 'ready\\n' >{shlex.quote(str(ready))}\n"
        f"while [ ! -f {shlex.quote(str(gate))} ]; do sleep 0.02; done\n"
        "i=0\n"
        'while [ "$i" -lt 300 ]; do\n'
        "  i=$((i + 1))\n"
        "  printf 'line-%s\\n' \"$i\"\n"
        "done\n"
        "printf 'removal-done\\n' >&2\n"
        "exit 0\n",
        encoding="utf-8",
    )
    stub.chmod(0o755)
    monkeypatch.setattr(
        deletion.shutil,
        "which",
        lambda name: str(stub) if name == "safe-rm" else None,
    )
    monkeypatch.setattr(deletion, "remove", _ORIGINAL_REMOVE)
    old = tmp_path / "old.log"
    old.write_text("old\n", encoding="utf-8")
    result: list[bool] = []

    def remove() -> None:
        """Remove the old log and record whether it succeeded."""
        result.append(_ORIGINAL_REMOVE(old))

    thread = threading.Thread(target=remove, daemon=True)
    thread.start()
    stdout, stderr = "", ""
    try:
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            captured = capsys.readouterr()
            stdout += captured.out
            stderr += captured.err
            if (
                ready.exists()
                and "logs: running " in stderr
                and "logs: removal-start" in stdout
            ):
                break
            time.sleep(0.02)
        assert thread.is_alive(), "the removal returned before the child was released"
        assert "logs: running " in stderr
        assert "logs: removal-start" in stdout
        assert "logs: line-300" not in stdout
    finally:
        gate.write_text("release\n", encoding="utf-8")
        thread.join(timeout=10)
    captured = capsys.readouterr()
    stdout += captured.out
    stderr += captured.err
    assert not thread.is_alive()
    assert result == [True]
    assert "logs: line-1" in stdout
    assert "logs: line-300" in stdout
    assert "logs: removal-done" in stderr


def test_deletion_forwards_report_and_stage(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The deletion transport receives the caller's report and stage."""
    stub = tmp_path / "safe-rm"
    stub.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    stub.chmod(0o755)
    monkeypatch.setattr(
        deletion.shutil,
        "which",
        lambda name: str(stub) if name == "safe-rm" else None,
    )
    report = stream.Report(frozenset(), None)
    received: dict[str, object] = {}

    def fake_run(
        argv: tuple[str, ...],
        *,
        display: stream.Display,
        label: str,
        check: bool,
        report: stream.Report | None,
        stage: str,
    ) -> process.Completed:
        """Capture the stream.run arguments without spawning a child."""
        received["argv"] = argv
        received["display"] = display
        received["label"] = label
        received["check"] = check
        received["report"] = report
        received["stage"] = stage
        return process.Completed(argv=argv, returncode=0, stdout="", stderr="")

    monkeypatch.setattr(deletion.stream, "run", fake_run)
    monkeypatch.setattr(deletion, "remove", _ORIGINAL_REMOVE)
    old = tmp_path / "old.log"
    old.write_text("old\n", encoding="utf-8")
    assert deletion.remove(old, report=report, stage="health")
    assert received == {
        "argv": (str(stub), "-f", "--", str(old)),
        "display": stream.Display.LIVE,
        "label": "logs",
        "check": False,
        "report": report,
        "stage": "health",
    }
