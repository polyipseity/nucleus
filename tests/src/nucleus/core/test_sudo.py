"""Behaviour of the shared sudo session: one prompt, a thread refresh, and verification."""

import io
import sys
import threading
import time
from collections.abc import Sequence
from pathlib import Path
from types import SimpleNamespace
from typing import NoReturn

import pytest

from nucleus.core import process, stream, sudo
from nucleus.core.sudo import SudoAuthError, SudoSession, is_interactive

"""Public API of this test module (empty)."""
__all__ = ()


class _Runner:
    """Record stream.run calls and answer with scripted statuses."""

    def __init__(self, statuses: Sequence[int] = (0,)) -> None:
        """Hold the statuses to return, keeping the last one for repeated calls."""
        self.calls: list[tuple[tuple[str, ...], dict[str, object]]] = []
        self.statuses = list(statuses)
        self.stderr = ""

    def __call__(self, argv: Sequence[str], **options: object) -> process.Completed:
        """Record the invocation and return its scripted result."""
        self.calls.append((tuple(argv), options))
        status = self.statuses.pop(0) if len(self.statuses) > 1 else self.statuses[0]
        return process.Completed(
            argv=tuple(argv),
            returncode=status,
            stdout="",
            stderr=self.stderr if status != 0 else "",
        )


def _ignore_wait(elapsed: int) -> None:
    """Record nothing when the never-printed watch marker has not appeared."""
    del elapsed


def _never_expire(wait: stream.WaitExpired) -> NoReturn:
    """Fail the test if the watch ever expires."""
    raise AssertionError(f"unexpected expiry: {wait}")


@pytest.mark.parametrize(
    ("stdin_tty", "stderr_tty", "expected"),
    (
        (True, True, True),
        (False, True, False),
        (True, False, False),
        (False, False, False),
    ),
)
def test_interactive_requires_stdin_and_stderr_tty(
    stdin_tty: bool,
    stderr_tty: bool,
    expected: bool,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Both stdin and stderr must be terminals for an interactive prompt."""
    monkeypatch.setattr(sudo.sys, "stdin", SimpleNamespace(isatty=lambda: stdin_tty))
    monkeypatch.setattr(sudo.sys, "stderr", SimpleNamespace(isatty=lambda: stderr_tty))
    assert is_interactive() is expected


def test_start_is_idempotent_and_prompts_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A second start returns the same session without a second prompt or thread."""
    runner = _Runner()
    monkeypatch.setattr(sudo.stream, "run", runner)
    session = SudoSession(interactive=True, interval=3600)
    try:
        assert session.start() is session
        assert session.start() is session
        assert [argv for argv, _ in runner.calls] == [("sudo", "-v")]
    finally:
        session.stop()


def test_start_prompts_once_with_a_live_inherited_sudo_v(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The interactive start runs one live sudo -v over the inherited terminal."""
    runner = _Runner()
    monkeypatch.setattr(sudo.stream, "run", runner)
    session = SudoSession(interactive=True, interval=3600).start()
    try:
        argv, options = runner.calls[0]
        assert argv == ("sudo", "-v")
        assert options["display"] is stream.Display.LIVE
        assert options["stdio"] is stream.Stdio.INHERIT
        assert options["label"] == "sudo"
        assert options["reason"] is None
        assert options["check"] is False
    finally:
        session.stop()


def test_noninteractive_start_never_prompts_and_fails_without_ticket(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A noninteractive start checks the ticket hidden and never prompts."""
    runner = _Runner((1,))
    monkeypatch.setattr(sudo.stream, "run", runner)
    session = SudoSession(interactive=False, interval=3600)
    with pytest.raises(SudoAuthError):
        session.start()
    assert [argv for argv, _ in runner.calls] == [("sudo", "-n", "-v")]
    options = runner.calls[0][1]
    assert options["display"] is stream.Display.HIDDEN
    assert options["reason"] is stream.HiddenReason.BACKGROUND
    assert options["stdio"] is stream.Stdio.PIPE
    assert options["label"] == "sudo"
    session.stop()


@pytest.mark.parametrize("interactive", (True, False))
def test_start_failure_raises_sudo_auth_error(
    interactive: bool,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A failed initial authentication surfaces as SudoAuthError."""
    runner = _Runner((1,))
    monkeypatch.setattr(sudo.stream, "run", runner)
    session = SudoSession(interactive=interactive, interval=3600)
    with pytest.raises(SudoAuthError) as raised:
        session.start()
    assert "status 1" in str(raised.value)
    session.stop()


class _NoTerminal:
    """A stream stand-in that fails if a prompt path asks whether it is a tty."""

    def isatty(self) -> bool:
        """Fail because the noninteractive path must never probe a terminal."""
        raise AssertionError("noninteractive sudo must not inspect a terminal")


def test_noninteractive_start_is_hidden_and_never_checks_a_terminal(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Noninteractive start succeeds and fails without reading stdin or stderr."""
    monkeypatch.setattr(sudo.sys, "stdin", _NoTerminal())
    monkeypatch.setattr(sudo.sys, "stderr", _NoTerminal())
    runner = _Runner()
    monkeypatch.setattr(sudo.stream, "run", runner)
    session = SudoSession(interactive=False, interval=3600).start()
    try:
        argv, options = runner.calls[0]
        assert argv == ("sudo", "-n", "-v")
        assert options["display"] is stream.Display.HIDDEN
        assert options["reason"] is stream.HiddenReason.BACKGROUND
        assert options["stdio"] is stream.Stdio.PIPE
        assert options["label"] == "sudo"
        assert options["check"] is False
    finally:
        session.stop()

    failing = _Runner((1,))
    monkeypatch.setattr(sudo.stream, "run", failing)
    failed = SudoSession(interactive=False, interval=3600)
    with pytest.raises(SudoAuthError) as raised:
        failed.start()
    assert str(raised.value) == "sudo -n -v failed with status 1"
    assert failed.failure_reason == "sudo -n -v failed with status 1"
    assert [argv for argv, _options in failing.calls] == [("sudo", "-n", "-v")]
    failed.stop()


def test_start_failure_is_cached_without_a_second_prompt(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A failed interactive prompt is reused by later starts and stays reported."""
    runner = _Runner((1,))
    runner.stderr = "a password is required"
    monkeypatch.setattr(sudo.stream, "run", runner)
    session = SudoSession(interactive=True, interval=3600)
    with pytest.raises(SudoAuthError) as first:
        session.start()
    assert str(first.value) == "sudo -v failed with status 1: a password is required"
    session._failure = None
    assert (
        session.failure_reason == "sudo -v failed with status 1: a password is required"
    )
    with pytest.raises(SudoAuthError) as second:
        session.start()
    assert str(second.value) == str(first.value)
    assert [argv for argv, _options in runner.calls] == [("sudo", "-v")]
    session.stop()


def test_refresher_runs_sudo_n_v_hidden_background_without_a_new_session(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The refresher is a daemon thread in this process using hidden sudo -n -v."""
    refreshed = threading.Event()
    calls: list[tuple[tuple[str, ...], dict[str, object]]] = []

    def fake(argv: Sequence[str], **options: object) -> process.Completed:
        """Record each call and wake the test once a hidden refresh appears."""
        calls.append((tuple(argv), options))
        if options["display"] is stream.Display.HIDDEN:
            refreshed.set()
        return process.Completed(argv=tuple(argv), returncode=0, stdout="", stderr="")

    monkeypatch.setattr(sudo.stream, "run", fake)
    session = SudoSession(interactive=True, interval=0.01).start()
    try:
        assert refreshed.wait(timeout=2), "refresher never ran"
        thread = session._thread
        assert isinstance(thread, threading.Thread)
        assert thread.daemon is True
        assert thread is not threading.current_thread()
        assert thread.name == "sudo-session"
        snapshot = list(calls)
        hidden = [
            (argv, options)
            for argv, options in snapshot
            if options["display"] is stream.Display.HIDDEN
        ]
        assert hidden
        argv, options = hidden[0]
        assert argv == ("sudo", "-n", "-v")
        assert options["reason"] is stream.HiddenReason.BACKGROUND
        assert options["label"] == "sudo"
        assert options["check"] is False
        assert "start_new_session" not in options
        assert all(argv[0] == "sudo" for argv, _ in snapshot)
    finally:
        session.stop()


def test_verify_refreshes_under_a_lock_and_reports_expiry(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify holds the session lock, records failure, and clears it on success."""
    holder: list[SudoSession] = []
    observed_locked: list[bool] = []
    statuses = iter((0, 1, 0))

    def fake(argv: Sequence[str], **options: object) -> process.Completed:
        """Record whether the session lock is held and answer the next status."""
        del options
        if holder:
            observed_locked.append(holder[0]._lock.locked())
        status = next(statuses)
        return process.Completed(
            argv=tuple(argv),
            returncode=status,
            stdout="",
            stderr="  sudo: a password is required \n",
        )

    monkeypatch.setattr(sudo.stream, "run", fake)
    session = SudoSession(interactive=True, interval=3600).start()
    holder.append(session)
    try:
        with pytest.raises(SudoAuthError) as raised:
            session.verify()
        assert observed_locked == [True]
        message = str(raised.value)
        assert "sudo -n -v" in message
        assert "status 1" in message
        assert message.endswith("sudo: a password is required")
        assert session._failure is not None
        assert session._failure.returncode == 1
        session.verify()
        assert observed_locked == [True, True]
        assert session._failure is None
    finally:
        session.stop()


def test_verify_failure_does_not_poison_a_later_start(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A failed verify followed by stop allows a fresh start prompt."""
    runner = _Runner((0, 1, 0))
    runner.stderr = "sudo: verification expired"
    monkeypatch.setattr(sudo.stream, "run", runner)
    session = SudoSession(interactive=True, interval=3600).start()
    try:
        with pytest.raises(SudoAuthError) as raised:
            session.verify()
        assert "sudo: verification expired" in str(raised.value)
        session.stop()
        runner.stderr = ""
        assert session.start() is session
        assert [argv for argv, _options in runner.calls] == [
            ("sudo", "-v"),
            ("sudo", "-n", "-v"),
            ("sudo", "-v"),
        ]
    finally:
        session.stop()


def test_verify_success_does_not_clear_the_cached_start_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A successful verify leaves the start-owned failure cache intact."""
    runner = _Runner((1, 0))
    runner.stderr = "a password is required"
    monkeypatch.setattr(sudo.stream, "run", runner)
    session = SudoSession(interactive=True, interval=3600)
    with pytest.raises(SudoAuthError) as first:
        session.start()
    session.verify()
    with pytest.raises(SudoAuthError) as second:
        session.start()
    assert str(second.value) == str(first.value)
    assert [argv for argv, _options in runner.calls] == [
        ("sudo", "-v"),
        ("sudo", "-n", "-v"),
    ]
    session.stop()


def test_stop_wakes_the_interval_wait_and_joins(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Stop wakes the long interval wait, joins quickly, and is safe twice."""
    runner = _Runner()
    monkeypatch.setattr(sudo.stream, "run", runner)
    session = SudoSession(interactive=True, interval=3600).start()
    thread = session._thread
    assert thread is not None
    started = time.monotonic()
    session.stop()
    assert time.monotonic() - started < 2
    assert not thread.is_alive()
    assert session._thread is None
    session.stop()


def test_refresh_interval_is_below_the_nixos_timeout() -> None:
    """The refresh interval stays well below the five-minute NixOS timeout."""
    assert 0 < sudo._REFRESH_SECONDS < 300


def test_no_keepalive_shell_is_spawned() -> None:
    """The module constructs no subprocess, detached shell, or new session."""
    source = Path(sudo.__file__).read_text(encoding="utf-8")
    for forbidden in ("subprocess", "/bin/sh", "start_new_session"):
        assert forbidden not in source


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="POSIX process groups are not available on Windows",
)
def test_watch_child_keeps_apply_session_for_sudo() -> None:
    """A watch child keeps this session and leads its own process group."""
    argv = (
        sys.executable,
        "-c",
        (
            "import os; "
            "print(int(os.getsid(os.getppid()) == os.getsid(0)), "
            "int(os.getpgrp() == os.getpid()))"
        ),
    )
    watch = stream.LockWatch(
        start_marker="never-printed",
        end_marker=None,
        deadline=5,
        interval=1,
        on_wait=_ignore_wait,
        on_expire=_never_expire,
    )
    completed = stream.run(
        argv,
        display=stream.Display.LIVE,
        label="sudo-check",
        watch=watch,
        check=False,
        out=io.StringIO(),
        err=io.StringIO(),
    )
    assert completed.ok
    same_session, own_group = (int(part) for part in completed.stdout.split())
    assert same_session == 1
    assert own_group == 1


def test_concurrent_start_prompts_once_and_keeps_failure_reason(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Two callers entering start together share one prompt and one failure owner."""
    entered = threading.Event()
    release = threading.Event()
    calls: list[tuple[str, ...]] = []

    def fake(argv: Sequence[str], **options: object) -> process.Completed:
        """Hold the first prompt until a second start is waiting on the lock."""
        del options
        calls.append(tuple(argv))
        entered.set()
        assert release.wait(timeout=2)
        return process.Completed(argv=tuple(argv), returncode=0, stdout="", stderr="")

    monkeypatch.setattr(sudo.stream, "run", fake)
    session = SudoSession(interactive=True, interval=3600)
    results: list[SudoSession] = []

    def start() -> None:
        """Call start and retain the returned session."""
        results.append(session.start())

    first = threading.Thread(target=start)
    first.start()
    assert entered.wait(timeout=2)
    second = threading.Thread(target=start)
    second.start()
    time.sleep(0.05)
    release.set()
    first.join(timeout=2)
    second.join(timeout=2)
    try:
        assert results == [session, session]
        assert calls == [("sudo", "-v")]
    finally:
        session.stop()
    failing = _Runner((1,))
    failing.stderr = "a password is required"
    monkeypatch.setattr(sudo.stream, "run", failing)
    failed = SudoSession(interactive=True, interval=3600)
    with pytest.raises(SudoAuthError) as raised:
        failed.start()
    assert str(raised.value) == ("sudo -v failed with status 1: a password is required")
    assert (
        failed.failure_reason == "sudo -v failed with status 1: a password is required"
    )
