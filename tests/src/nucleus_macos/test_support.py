"""Behavioural tests for the macOS activation support helpers."""

import sys

import pytest

from nucleus.core import process, stream
from nucleus_macos import _support

"""Public API of this test module (empty)."""
__all__ = ()


def test_capture_returns_probe_output_without_displaying(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A captured probe keeps both streams for the caller and writes no lines."""
    completed = _support.capture(
        (
            sys.executable,
            "-c",
            (
                "import sys; sys.stdout.write('probe-out\\n'); "
                "sys.stderr.write('probe-err\\n')"
            ),
        ),
        label="probe",
    )
    assert completed.returncode == 0
    assert completed.stdout.replace("\r\n", "\n") == "probe-out\n"
    assert completed.stderr.replace("\r\n", "\n") == "probe-err\n"
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == ""


def test_capture_returns_probe_failure_output_to_the_caller(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A failed probe returns its status and stderr instead of streaming them."""
    completed = _support.capture(
        (
            sys.executable,
            "-c",
            "import sys; sys.stderr.write('probe-failed\\n'); sys.exit(3)",
        ),
        label="probe",
    )
    assert completed.returncode == 3
    assert completed.stderr.replace("\r\n", "\n") == "probe-failed\n"
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == ""


def test_capture_delegates_through_run_with_a_hidden_display(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Every probe uses the hidden display and protocol reason of the run contract."""
    seen: list[tuple[tuple[str, ...], dict[str, object]]] = []

    def fake_run(argv: tuple[str, ...], **options: object) -> process.Completed:
        """Record one child invocation and report success."""
        seen.append((tuple(argv), options))
        return process.Completed(argv=tuple(argv), returncode=0, stdout="", stderr="")

    monkeypatch.setattr(_support, "run", fake_run)
    assert _support.capture(("/usr/bin/stat", "-f%u", "/dev/console")).returncode == 0
    argv, options = seen[0]
    assert argv == ("/usr/bin/stat", "-f%u", "/dev/console")
    assert options == {
        "label": None,
        "display": stream.Display.HIDDEN,
        "reason": stream.HiddenReason.PROTOCOL,
    }


def test_console_user_uses_hidden_probes_and_parses_the_session_user(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The device owner and the user name come from captured probes."""
    seen: list[tuple[str, ...]] = []

    def fake_capture(
        argv: tuple[str, ...], *, label: str | None = None
    ) -> process.Completed:
        """Answer the stat and id probes for one console session."""
        del label
        seen.append(tuple(argv))
        if argv[0] == "/usr/bin/stat":
            return process.Completed(tuple(argv), 0, "501\n", "")
        return process.Completed(tuple(argv), 0, "alice\n", "")

    def refuse_run(argv: tuple[str, ...], **options: object) -> process.Completed:
        """Fail when a console probe bypasses capture and streams."""
        raise AssertionError(f"console probe streamed: {argv} {options}")

    monkeypatch.setattr(_support, "capture", fake_capture)
    monkeypatch.setattr(_support, "run", refuse_run)
    user = _support.console_user()
    assert user == _support.ConsoleUser("501", "alice")
    assert seen == [
        ("/usr/bin/stat", "-f%u", "/dev/console"),
        ("/usr/bin/id", "-un", "501"),
    ]


def test_console_user_returns_none_when_the_id_probe_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A failing name lookup is reported as no console session."""
    results = iter(
        [
            process.Completed(
                ("/usr/bin/stat", "-f%u", "/dev/console"), 0, "501\n", ""
            ),
            process.Completed(("/usr/bin/id", "-un", "501"), 1, "", "no such user"),
        ]
    )

    def fake_capture(
        argv: tuple[str, ...], *, label: str | None = None
    ) -> process.Completed:
        """Return the queued stat and id results."""
        del argv, label
        return next(results)

    def refuse_run(argv: tuple[str, ...], **options: object) -> process.Completed:
        """Fail when a console probe bypasses capture and streams."""
        raise AssertionError(f"console probe streamed: {argv} {options}")

    monkeypatch.setattr(_support, "capture", fake_capture)
    monkeypatch.setattr(_support, "run", refuse_run)
    assert _support.console_user() is None
