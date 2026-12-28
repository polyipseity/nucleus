"""Behaviour of the shared sudo session: one prompt, a thread refresh, and verification."""

import inspect
import io
import os
import sys
import threading
import time
from collections.abc import Sequence
from pathlib import Path
from typing import NoReturn

import pytest

from nucleus.core import process, stream, sudo
from nucleus.core.sudo import SudoAuthError, SudoSession

"""Public API of this test module (empty)."""
__all__ = ()

"""The cached-ticket phrase noninteractive failures carry."""
_CACHED_TICKET = "(noninteractive mode requires a cached sudo ticket)"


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


def _set_interactive(monkeypatch: pytest.MonkeyPatch, interactive: bool) -> None:
    """Pin the session's internal interaction choice for one test."""
    monkeypatch.setattr(sudo, "is_interactive", lambda: interactive)


def test_strict_policy_exports_the_agreed_surface() -> None:
    """The module exports the strict environment name, prefix, and helpers."""
    assert sudo.NONINTERACTIVE_ENV == "NUCLEUS_NONINTERACTIVE"
    assert sudo.SUDO_PREFIX == ("sudo", "-n")
    for name in (
        "NONINTERACTIVE_ENV",
        "SUDO_PREFIX",
        "controlling_terminal_available",
        "is_interactive",
        "noninteractive_requested",
        "with_noninteractive_env",
    ):
        assert name in sudo.__all__


@pytest.mark.parametrize(
    ("value", "expected"),
    (
        ("1", True),
        ("0", False),
        ("true", False),
        ("yes", False),
        (" 1", False),
        ("", False),
        (None, False),
    ),
)
def test_noninteractive_requested_accepts_only_exact_one(
    value: str | None,
    expected: bool,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Only the exact value ``1`` requests noninteractive mode."""
    if value is None:
        monkeypatch.delenv(sudo.NONINTERACTIVE_ENV, raising=False)
    else:
        monkeypatch.setenv(sudo.NONINTERACTIVE_ENV, value)
    assert sudo.noninteractive_requested() is expected


def test_with_noninteractive_env_copies_and_marks_the_environment() -> None:
    """The helper copies the base mapping, forces the marker, and leaves base alone."""
    base = {"LANG": "C", sudo.NONINTERACTIVE_ENV: "0"}
    marked = sudo.with_noninteractive_env(base)
    assert marked == {"LANG": "C", sudo.NONINTERACTIVE_ENV: "1"}
    assert base[sudo.NONINTERACTIVE_ENV] == "0"


def test_controlling_terminal_probe_opens_rw_checks_tty_and_closes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The probe opens ``/dev/tty`` read-write, asks isatty, and always closes."""
    calls: list[tuple[object, ...]] = []

    def open_tty(path: str, flags: int) -> int:
        """Record the terminal open and return a distinctive descriptor."""
        calls.append(("open", path, flags))
        return 9

    def isatty(fd: int) -> bool:
        """Record the terminal check for the opened descriptor."""
        calls.append(("isatty", fd))
        return True

    def close(fd: int) -> None:
        """Record that the descriptor is released."""
        calls.append(("close", fd))

    monkeypatch.setattr(sudo.os, "open", open_tty)
    monkeypatch.setattr(sudo.os, "isatty", isatty)
    monkeypatch.setattr(sudo.os, "close", close)
    assert sudo.controlling_terminal_available() is True
    assert calls == [
        ("open", "/dev/tty", os.O_RDWR),
        ("isatty", 9),
        ("close", 9),
    ]


def test_controlling_terminal_probe_returns_false_when_not_a_tty(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A descriptor that is not a terminal reports unavailable and still closes."""
    closed: list[int] = []
    monkeypatch.setattr(sudo.os, "open", lambda _path, _flags: 4)
    monkeypatch.setattr(sudo.os, "isatty", lambda _fd: False)
    monkeypatch.setattr(sudo.os, "close", closed.append)
    assert sudo.controlling_terminal_available() is False
    assert closed == [4]


def test_controlling_terminal_probe_returns_false_when_open_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An expected terminal-open OSError reports unavailable without checking isatty."""
    monkeypatch.setattr(
        sudo.os, "open", lambda _path, _flags: (_ for _ in ()).throw(OSError("ENXIO"))
    )
    monkeypatch.setattr(
        sudo.os,
        "isatty",
        lambda _fd: pytest.fail("isatty must not run without an open descriptor"),
    )
    monkeypatch.setattr(sudo.os, "close", lambda _fd: pytest.fail("nothing to close"))
    assert sudo.controlling_terminal_available() is False


def test_controlling_terminal_probe_closes_when_isatty_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An unexpected isatty failure still releases the descriptor and propagates."""
    closed: list[int] = []
    monkeypatch.setattr(sudo.os, "open", lambda _path, _flags: 7)
    monkeypatch.setattr(
        sudo.os, "isatty", lambda _fd: (_ for _ in ()).throw(RuntimeError("boom"))
    )
    monkeypatch.setattr(sudo.os, "close", closed.append)
    with pytest.raises(RuntimeError, match="boom"):
        sudo.controlling_terminal_available()
    assert closed == [7]


@pytest.mark.parametrize(
    ("strict", "terminal", "expected"),
    (
        (False, True, True),
        (False, False, False),
        (True, True, False),
        (True, False, False),
    ),
)
def test_is_interactive_requires_unmarked_env_and_controlling_terminal(
    strict: bool,
    terminal: bool,
    expected: bool,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Strict mode wins over an available controlling terminal."""
    if strict:
        monkeypatch.setenv(sudo.NONINTERACTIVE_ENV, "1")
    else:
        monkeypatch.delenv(sudo.NONINTERACTIVE_ENV, raising=False)
    monkeypatch.setattr(sudo, "controlling_terminal_available", lambda: terminal)
    assert sudo.is_interactive() is expected


def test_is_interactive_skips_the_terminal_probe_in_strict_mode(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Strict mode answers false without probing the controlling terminal."""
    monkeypatch.setenv(sudo.NONINTERACTIVE_ENV, "1")
    monkeypatch.setattr(
        sudo,
        "controlling_terminal_available",
        lambda: pytest.fail("strict mode must not probe a terminal"),
    )
    assert sudo.is_interactive() is False


def test_session_constructor_resolves_interaction_internally(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The constructor exposes no caller-supplied interaction override."""
    parameters = inspect.signature(SudoSession).parameters
    assert "interactive" not in parameters
    assert "interval" in parameters
    _set_interactive(monkeypatch, False)
    assert SudoSession()._interactive is False
    _set_interactive(monkeypatch, True)
    assert SudoSession()._interactive is True


def test_start_is_idempotent_and_prompts_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A second start returns the same session without a second prompt or thread."""
    _set_interactive(monkeypatch, True)
    runner = _Runner()
    monkeypatch.setattr(sudo.stream, "run", runner)
    session = SudoSession(interval=3600)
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
    _set_interactive(monkeypatch, True)
    runner = _Runner()
    monkeypatch.setattr(sudo.stream, "run", runner)
    session = SudoSession(interval=3600).start()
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
    _set_interactive(monkeypatch, False)
    runner = _Runner((1,))
    monkeypatch.setattr(sudo.stream, "run", runner)
    session = SudoSession(interval=3600)
    with pytest.raises(SudoAuthError) as raised:
        session.start()
    assert str(raised.value) == f"sudo -n -v failed with status 1 {_CACHED_TICKET}"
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
    _set_interactive(monkeypatch, interactive)
    runner = _Runner((1,))
    monkeypatch.setattr(sudo.stream, "run", runner)
    session = SudoSession(interval=3600)
    with pytest.raises(SudoAuthError) as raised:
        session.start()
    message = str(raised.value)
    assert "status 1" in message
    if interactive:
        assert message == "sudo -v failed with status 1"
    else:
        assert _CACHED_TICKET in message
    session.stop()


def test_noninteractive_start_is_hidden_and_never_probes_a_terminal(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Strict mode starts hidden without inspecting stdin, stderr, or /dev/tty."""
    monkeypatch.setenv(sudo.NONINTERACTIVE_ENV, "1")
    monkeypatch.setattr(
        sudo,
        "controlling_terminal_available",
        lambda: pytest.fail("strict noninteractive must not probe a terminal"),
    )
    runner = _Runner((1,))
    runner.stderr = "sudo: a password is required"
    monkeypatch.setattr(sudo.stream, "run", runner)
    session = SudoSession(interval=3600)
    with pytest.raises(SudoAuthError) as raised:
        session.start()
    expected = (
        f"sudo -n -v failed with status 1 {_CACHED_TICKET}: "
        "sudo: a password is required"
    )
    assert str(raised.value) == expected
    assert session.failure_reason == expected
    assert [argv for argv, _options in runner.calls] == [("sudo", "-n", "-v")]
    options = runner.calls[0][1]
    assert options["display"] is stream.Display.HIDDEN
    assert options["reason"] is stream.HiddenReason.BACKGROUND
    assert options["stdio"] is stream.Stdio.PIPE
    assert options["label"] == "sudo"
    assert options["check"] is False
    session.stop()


def test_start_failure_is_cached_without_a_second_prompt(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A failed interactive prompt is reused by later starts and stays reported."""
    _set_interactive(monkeypatch, True)
    runner = _Runner((1,))
    runner.stderr = "a password is required"
    monkeypatch.setattr(sudo.stream, "run", runner)
    session = SudoSession(interval=3600)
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
    _set_interactive(monkeypatch, True)
    refreshed = threading.Event()
    calls: list[tuple[tuple[str, ...], dict[str, object]]] = []

    def fake(argv: Sequence[str], **options: object) -> process.Completed:
        """Record each call and wake the test once a hidden refresh appears."""
        calls.append((tuple(argv), options))
        if options["display"] is stream.Display.HIDDEN:
            refreshed.set()
        return process.Completed(argv=tuple(argv), returncode=0, stdout="", stderr="")

    monkeypatch.setattr(sudo.stream, "run", fake)
    session = SudoSession(interval=0.01).start()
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
    _set_interactive(monkeypatch, True)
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
    session = SudoSession(interval=3600).start()
    holder.append(session)
    try:
        with pytest.raises(SudoAuthError) as raised:
            session.verify()
        assert observed_locked == [True]
        message = str(raised.value)
        assert "sudo -n -v" in message
        assert "status 1" in message
        assert _CACHED_TICKET not in message
        assert message.endswith("sudo: a password is required")
        assert session._failure is not None
        assert session._failure.returncode == 1
        session.verify()
        assert observed_locked == [True, True]
        assert session._failure is None
    finally:
        session.stop()


def test_verify_failure_in_strict_mode_names_the_cached_ticket_requirement(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A noninteractive verify failure carries the cached-ticket explanation."""
    _set_interactive(monkeypatch, False)
    runner = _Runner((0, 1))
    runner.stderr = "sudo: a password is required"
    monkeypatch.setattr(sudo.stream, "run", runner)
    session = SudoSession(interval=3600).start()
    try:
        with pytest.raises(SudoAuthError) as raised:
            session.verify()
        message = str(raised.value)
        assert "sudo -n -v failed with status 1" in message
        assert _CACHED_TICKET in message
        assert message.endswith("sudo: a password is required")
    finally:
        session.stop()


def test_verify_failure_does_not_poison_a_later_start(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A failed verify followed by stop allows a fresh start prompt."""
    _set_interactive(monkeypatch, True)
    runner = _Runner((0, 1, 0))
    runner.stderr = "sudo: verification expired"
    monkeypatch.setattr(sudo.stream, "run", runner)
    session = SudoSession(interval=3600).start()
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
    _set_interactive(monkeypatch, True)
    runner = _Runner((1, 0))
    runner.stderr = "a password is required"
    monkeypatch.setattr(sudo.stream, "run", runner)
    session = SudoSession(interval=3600)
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
    _set_interactive(monkeypatch, True)
    runner = _Runner()
    monkeypatch.setattr(sudo.stream, "run", runner)
    session = SudoSession(interval=3600).start()
    thread = session._thread
    assert thread is not None
    started = time.monotonic()
    session.stop()
    assert time.monotonic() - started < 2
    assert not thread.is_alive()
    assert session._thread is None
    session.stop()


def test_stop_bounds_the_refresher_join(monkeypatch: pytest.MonkeyPatch) -> None:
    """Stop returns at the bounded join even while a hidden refresh is blocked."""
    _set_interactive(monkeypatch, True)
    monkeypatch.setattr(sudo, "_STOP_JOIN_SECONDS", 0.05)
    entered = threading.Event()
    release = threading.Event()

    def fake(argv: Sequence[str], **options: object) -> process.Completed:
        """Block a hidden refresh until the test releases it."""
        if options.get("display") is stream.Display.HIDDEN:
            entered.set()
            assert release.wait(timeout=5)
        return process.Completed(argv=tuple(argv), returncode=0, stdout="", stderr="")

    monkeypatch.setattr(sudo.stream, "run", fake)
    session = SudoSession(interval=0.01).start()
    thread = session._thread
    assert thread is not None
    try:
        assert entered.wait(timeout=2)
        started = time.monotonic()
        session.stop()
        elapsed = time.monotonic() - started
    finally:
        release.set()
    thread.join(timeout=2)
    assert elapsed < 1
    assert not thread.is_alive()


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
    _set_interactive(monkeypatch, True)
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
    session = SudoSession(interval=3600)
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
    failed = SudoSession(interval=3600)
    with pytest.raises(SudoAuthError) as raised:
        failed.start()
    assert str(raised.value) == ("sudo -v failed with status 1: a password is required")
    assert (
        failed.failure_reason == "sudo -v failed with status 1: a password is required"
    )
