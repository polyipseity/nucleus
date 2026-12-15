"""Tests for the DSC v3 engine wrapper."""

import pathlib
from collections.abc import Sequence

import pytest

from nucleus.core import process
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

    def _run(argv: Sequence[str], *, check: bool = True) -> process.Completed:
        """Record the argv and report success."""
        assert check is False
        launched.append(tuple(argv))
        return process.Completed(argv=tuple(argv), returncode=0, stdout="", stderr="")

    monkeypatch.setattr(engine.process, "run", _run)
    engine.run_config(verb, document)
    assert launched == [
        ("dsc", "config", verb.value, "--file", str(document)),
    ]


def test_the_run_reports_through_the_console_helper(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    found_engine: None,
) -> None:
    """The invocation reports one F1 line through ``nucleus.core.output``."""
    document = tmp_path / "packages.dsc.yml"
    calls: list[tuple[tuple[object, ...], dict[str, object]]] = []

    def _run(argv: Sequence[str], *, check: bool = True) -> process.Completed:
        """Report success without spawning the engine."""
        return process.Completed(argv=tuple(argv), returncode=0, stdout="", stderr="")

    def _emit(*args: object, **kwargs: object) -> None:
        """Record one console helper call."""
        calls.append((args, kwargs))

    monkeypatch.setattr(engine.process, "run", _run)
    monkeypatch.setattr(engine.output, "emit", _emit)
    engine.run_config(engine.Verb.SET, document)
    assert len(calls) == 1
    args, kwargs = calls[0]
    assert args == ("dsc", f"Running DSC config set: {document}")
    assert kwargs["level"] is None


def test_a_nonzero_exit_raises_with_the_captured_output(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    found_engine: None,
) -> None:
    """A non-zero exit carries the status, document, stdout, and stderr."""
    document = tmp_path / "packages.dsc.yml"

    def _run(argv: Sequence[str], *, check: bool = True) -> process.Completed:
        """Return a failed completion carrying both streams."""
        assert check is False
        return process.Completed(
            argv=tuple(argv),
            returncode=5,
            stdout="stdout detail\n",
            stderr="stderr detail\n",
        )

    monkeypatch.setattr(engine.process, "run", _run)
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

    def _run(argv: Sequence[str], *, check: bool = True) -> process.Completed:
        """Fail the test if the process seam is reached."""
        spawned.append(tuple(argv))
        raise AssertionError("process.run must not be called without an engine")

    monkeypatch.setattr(engine.process, "run", _run)
    with pytest.raises(engine.DscEngineError) as caught:
        engine.run_config(engine.Verb.GET, tmp_path / "packages.dsc.yml")
    message = str(caught.value)
    assert "dsc" in message
    assert "Microsoft.DSC" in message
    assert "PATH" in message
    assert spawned == []
