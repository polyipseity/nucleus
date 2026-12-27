"""Behaviour of the live Ollama child runner."""

import sys
import threading
import time
from pathlib import Path

import pytest

from nucleus_ai import context, ollama

"""Public API of this test module (empty)."""
__all__ = ()

"""The resolved endpoint the child receives through ``OLLAMA_HOST``."""
_ENVIRONMENT = context.Environment(
    host="MacBook",
    ollama_host="127.0.0.1:11434",
    timeout=60,
    poll=2,
    timeout_text="60",
    poll_text="2",
    sync_profile="",
)


def test_ollama_streams_generation_wait(
    tmp_path: Path, capfd: pytest.CaptureFixture[str]
) -> None:
    """An inherited Ollama child announces its label while its output streams."""
    ready = tmp_path / "pull.ready"
    gate = tmp_path / "pull.gate"
    code = (
        "import os, pathlib, sys, time; "
        "sys.stdout.write('pull-start\\n'); sys.stdout.flush(); "
        "sys.stdout.write(f\"host={os.environ.get('OLLAMA_HOST')}\\n\"); "
        "sys.stdout.flush(); "
        f"pathlib.Path({str(ready)!r}).write_text('ready', encoding='utf-8'); "
        "deadline = time.monotonic() + 5\n"
        f"while not pathlib.Path({str(gate)!r}).exists() "
        "and time.monotonic() < deadline: time.sleep(0.01)\n"
        "sys.stdout.write('pull-end\\n'); sys.stderr.write('pull-note\\n')"
    )
    result: list[int] = []
    thread = threading.Thread(
        target=lambda: result.append(
            ollama.stream((sys.executable, "-u", "-c", code), _ENVIRONMENT)
        )
    )
    thread.start()
    stdout, stderr = "", ""
    try:
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            captured = capfd.readouterr()
            stdout += captured.out
            stderr += captured.err
            if (
                ready.exists()
                and "ai: running " in stderr
                and "pull-start" in stdout
                and "host=127.0.0.1:11434" in stdout
            ):
                break
            time.sleep(0.02)
        assert thread.is_alive(), "the wait returned before the child was released"
        assert "ai: running " in stderr
        assert "pull-start" in stdout
        assert "host=127.0.0.1:11434" in stdout
        assert "pull-end" not in stdout
    finally:
        gate.write_text("release\n", encoding="utf-8")
        thread.join(timeout=10)
    captured = capfd.readouterr()
    stdout += captured.out
    stderr += captured.err
    assert not thread.is_alive()
    assert result == [0]
    assert "pull-end" in stdout
    assert "pull-note" in stderr
    assert "ai: running " in stderr


def test_ollama_list_streams_live_to_stderr_and_parses_stdout_apart(
    monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
) -> None:
    """The list probe shows its table on stderr while stdout stays parsed state."""
    real_run = ollama.core_stream.run
    code = (
        "import sys; sys.stdout.write('NAME ID SIZE MODIFIED\\n'); "
        "sys.stdout.write('gemma4:latest abc 1 GB now\\n'); "
        "sys.stderr.write('list-note\\n')"
    )
    observed: list[dict[str, object]] = []

    def run(argv, **options):
        """Run the real child with the live list options and record them."""
        observed.append(dict(options))
        return real_run((sys.executable, "-c", code), **options)

    monkeypatch.setattr(ollama.core_stream, "run", run)

    assert ollama.responding(_ENVIRONMENT)
    assert ollama.installed(_ENVIRONMENT) == ("gemma4:latest",)

    captured = capfd.readouterr()
    assert captured.out == ""
    assert "ai: running " in captured.err
    assert "ai: NAME ID SIZE MODIFIED" in captured.err
    assert "ai: gemma4:latest abc 1 GB now" in captured.err
    assert "ai: list-note" in captured.err
    assert all(
        options["display"] is ollama.core_stream.Display.LIVE
        and options["label"] == "ai"
        and options["out"] is sys.stderr
        and options["err"] is sys.stderr
        for options in observed
    )
