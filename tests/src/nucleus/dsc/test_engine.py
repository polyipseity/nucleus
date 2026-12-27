"""Tests for the DSC v3 engine wrapper."""

import io
import pathlib
import sys
import threading
import time
from collections.abc import Sequence

import pytest

from nucleus.core import process, stream
from nucleus.dsc import engine

"""Public API of this test module (empty)."""
__all__ = ()


@pytest.fixture
def found_engine(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make the engine lookup resolve ``dsc`` on PATH without spawning it."""
    monkeypatch.setattr(engine.shutil, "which", lambda _name: "/fake/dsc")


@pytest.mark.parametrize("verb", [engine.Verb.GET, engine.Verb.SET, engine.Verb.TEST])
def test_each_verb_builds_the_exact_argv(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    found_engine: None,
    verb: engine.Verb,
) -> None:
    """The wrapper passes ``dsc config <verb> --file <document>`` exactly."""
    document = tmp_path / "packages.dsc.yml"
    launched: list[tuple[str, ...]] = []

    def _run(argv: Sequence[str], **options: object) -> process.Completed:
        """Record the argv and report success."""
        assert options["check"] is False
        assert options["display"] is stream.Display.LIVE
        assert options["label"] == "dsc"
        launched.append(tuple(argv))
        return process.Completed(argv=tuple(argv), returncode=0, stdout="", stderr="")

    monkeypatch.setattr(engine.stream, "run", _run)
    engine.run_config(verb, document)
    assert launched == [
        ("dsc", "config", verb.value, "--file", str(document)),
    ]


def test_the_run_delegates_to_the_live_stream_with_its_label(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    found_engine: None,
) -> None:
    """The invocation streams live under the ``dsc`` label."""
    document = tmp_path / "packages.dsc.yml"
    calls: list[dict[str, object]] = []

    def _run(argv: Sequence[str], **options: object) -> process.Completed:
        """Record the stream options and report success."""
        calls.append(options)
        return process.Completed(argv=tuple(argv), returncode=0, stdout="", stderr="")

    monkeypatch.setattr(engine.stream, "run", _run)
    engine.run_config(engine.Verb.SET, document)
    assert len(calls) == 1
    assert calls[0]["display"] is stream.Display.LIVE
    assert calls[0]["label"] == "dsc"
    assert calls[0]["check"] is False


def test_a_nonzero_exit_raises_with_the_captured_output(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    found_engine: None,
) -> None:
    """A non-zero exit carries the status, document, stdout, and stderr."""
    document = tmp_path / "packages.dsc.yml"

    def _run(argv: Sequence[str], **options: object) -> process.Completed:
        """Return a failed completion carrying both streams."""
        assert options["check"] is False
        return process.Completed(
            argv=tuple(argv),
            returncode=5,
            stdout="stdout detail\n",
            stderr="stderr detail\n",
        )

    monkeypatch.setattr(engine.stream, "run", _run)
    with pytest.raises(engine.DscEngineError) as caught:
        engine.run_config(engine.Verb.TEST, document)
    message = str(caught.value)
    assert "exit code 5" in message
    assert str(document) in message
    assert "stdout detail" in message
    assert "stderr detail" in message


def test_a_missing_engine_is_a_hard_error(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Absence on PATH raises with what to install, before any spawn."""
    monkeypatch.setattr(engine.shutil, "which", lambda _name: None)
    spawned: list[tuple[str, ...]] = []

    def _run(argv: Sequence[str], **_options: object) -> process.Completed:
        """Fail the test if the stream seam is reached."""
        spawned.append(tuple(argv))
        raise AssertionError("stream.run must not be called without an engine")

    monkeypatch.setattr(engine.stream, "run", _run)
    with pytest.raises(engine.DscEngineError) as caught:
        engine.run_config(engine.Verb.GET, tmp_path / "packages.dsc.yml")
    message = str(caught.value)
    assert "dsc" in message
    assert "Microsoft.DSC" in message
    assert "PATH" in message
    assert spawned == []


def test_dsc_engine_invocation_streams_live(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    found_engine: None,
) -> None:
    """The engine invocation shows its label and marker before the child exits."""
    document = tmp_path / "packages.dsc.yml"
    gate = tmp_path / "dsc-gate"
    ready = tmp_path / "dsc.ready"
    marker = "dsc-live-marker"
    out_buf = io.StringIO()
    err_buf = io.StringIO()
    monkeypatch.setattr(sys, "stdout", out_buf)
    monkeypatch.setattr(sys, "stderr", err_buf)
    seen: list[tuple[tuple[str, ...], stream.Display, str, bool]] = []
    real_run = stream.run

    def run(
        argv: Sequence[str],
        *,
        display: stream.Display,
        label: str,
        check: bool = False,
        report: stream.Report | None = None,
        stage: str = "",
    ) -> process.Completed:
        """Record the options and stream a gated marker child instead."""
        seen.append((tuple(argv), display, label, check))
        code = (
            "import pathlib, sys, time\n"
            "sys.stdout.reconfigure(newline='\\n')\n"
            f"pathlib.Path({str(ready)!r}).write_text('ready', encoding='utf-8')\n"
            f"print({marker!r}, flush=True)\n"
            f"while not pathlib.Path({str(gate)!r}).exists():\n"
            "    time.sleep(0.01)\n"
        )
        return real_run(
            (sys.executable, "-u", "-c", code),
            display=display,
            label=label,
            check=check,
        )

    monkeypatch.setattr(stream, "run", run)
    outcome: list[process.Completed] = []
    errors_seen: list[BaseException] = []

    def target() -> None:
        """Run the engine invocation and retain its result or exception."""
        try:
            outcome.append(engine.run_config(engine.Verb.TEST, document))
        except BaseException as error:  # noqa: BLE001 -- re-raised after the join
            errors_seen.append(error)

    thread = threading.Thread(target=target)
    thread.start()
    deadline = time.monotonic() + 5.0
    try:
        while marker not in out_buf.getvalue() + err_buf.getvalue():
            assert thread.is_alive(), "child exited before its marker was displayed"
            assert time.monotonic() < deadline, "marker was never displayed"
            time.sleep(0.01)
        assert thread.is_alive()
    finally:
        gate.write_text("go", encoding="utf-8")
    thread.join(timeout=5.0)
    assert not thread.is_alive(), "engine call blocked after releasing the child"
    assert not errors_seen, errors_seen
    assert seen[0][0] == ("dsc", "config", "test", "--file", str(document))
    assert seen[0][1] is stream.Display.LIVE
    assert seen[0][2] == "dsc"
    assert seen[0][3] is False
    assert outcome[0].ok
    assert outcome[0].stdout == marker + "\n"
    assert f"dsc: {marker}\n" in out_buf.getvalue()
    assert err_buf.getvalue().startswith("dsc: running ")
    assert "dsc: " in err_buf.getvalue()
