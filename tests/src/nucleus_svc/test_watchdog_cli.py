"""The watchdog command entry point: flag parsing, error lines, and forwarding."""

import pytest

from nucleus_svc import watchdog, watchdog_cli

"""Public API of this test module (empty)."""
__all__ = ()


def test_no_flags_run_one_default_watchdog_pass(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """No flags forward the default one-shot run with no scope restriction."""
    seen: list[tuple[bool, str | None]] = []

    def run(*, oneshot: bool, scope: str | None, **kwargs: object) -> int:
        """Record the options and return success."""
        seen.append((oneshot, scope))
        return 0

    monkeypatch.setattr(watchdog_cli.watchdog, "run", run)
    assert watchdog_cli.main(()) == 0
    assert seen == [(False, None)]


def test_the_flags_reach_the_watchdog_run(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``--oneshot`` reads its boolean and ``--scope`` forwards its value."""
    seen: list[tuple[bool, str | None]] = []

    def run(*, oneshot: bool, scope: str | None, **kwargs: object) -> int:
        """Record the options and return a distinct status."""
        seen.append((oneshot, scope))
        return 4

    monkeypatch.setattr(watchdog_cli.watchdog, "run", run)
    assert watchdog_cli.main(("--scope", "system", "--oneshot", "true")) == 4
    assert seen == [(True, "system")]


def test_an_unknown_flag_reports_one_error_and_exits_two(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A flag outside the accepted pair is a usage error."""

    def run(*, oneshot: bool, scope: str | None, **kwargs: object) -> int:
        """Fail if the watchdog is reached despite the parse error."""
        raise AssertionError("watchdog.run must not be called")

    monkeypatch.setattr(watchdog_cli.watchdog, "run", run)
    assert watchdog_cli.main(("--watch", "x")) == 2
    assert capsys.readouterr().err == (
        "svc: error: unknown option '--watch'\n"
        "usage: nucleus svc daemon watchdog [options]\n"
    )


def test_a_flag_without_a_value_reports_one_error_and_exits_two(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A dangling flag is a usage error naming the flag."""

    def run(*, oneshot: bool, scope: str | None, **kwargs: object) -> int:
        """Fail if the watchdog is reached despite the parse error."""
        raise AssertionError("watchdog.run must not be called")

    monkeypatch.setattr(watchdog_cli.watchdog, "run", run)
    assert watchdog_cli.main(("--scope",)) == 2
    assert capsys.readouterr().err == (
        "svc: error: --scope needs a value\n"
        "usage: nucleus svc daemon watchdog [options]\n"
    )


def test_a_watchdog_failure_reports_one_error_and_exits_one(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The watchdog's failure line keeps the service command label."""

    def run(*, oneshot: bool, scope: str | None, **kwargs: object) -> int:
        """Raise the watchdog domain failure."""
        raise watchdog.WatchdogError("iteration failed")

    monkeypatch.setattr(watchdog_cli.watchdog, "run", run)
    assert watchdog_cli.main(()) == 1
    assert capsys.readouterr().err == ("system services: error: iteration failed\n")


def test_a_sequence_of_flags_is_accepted(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The shared parser accepts a sequence and forwards both values."""
    seen: list[tuple[bool, str | None]] = []

    def run(*, oneshot: bool, scope: str | None, **kwargs: object) -> int:
        """Record the parsed values and return success."""
        seen.append((oneshot, scope))
        return 0

    monkeypatch.setattr(watchdog_cli.watchdog, "run", run)
    assert watchdog_cli.main(("--oneshot", "yes", "--scope", "user")) == 0
    assert seen == [(True, "user")]
