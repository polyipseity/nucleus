"""Behaviour of ``services_menu``: the cache order and the console-user guard."""

import pytest

from nucleus_macos import services_menu

"""Public API of this test module (empty)."""
__all__ = ()


def test_refresh_kills_pbs_before_rebuilding_the_database(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """pbs caches the enabled state, so it is killed before lsregister rebuilds."""
    seen: list[tuple[str, ...]] = []
    monkeypatch.setattr(services_menu.time, "sleep", lambda _s: None)
    monkeypatch.setattr(
        services_menu._support, "run", lambda argv: seen.append(tuple(argv))
    )

    services_menu.refresh()

    names = [argv[0] for argv in seen]
    assert names == [
        "/usr/bin/killall",
        services_menu.LSREGISTER,
        "/usr/bin/killall",
        "/usr/bin/killall",
    ]
    assert seen[1][1:3] == ("-kill", "-domain")


def test_the_rescan_runs_in_the_console_users_session(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """As root it would refresh root's Services instead."""
    seen: list[tuple[str, ...]] = []

    class Completed:
        """The rescan that succeeded."""

        returncode = 0

    def run(argv: tuple[str, ...]) -> Completed:
        """Record the invocation."""
        seen.append(tuple(argv))
        return Completed()

    monkeypatch.setattr(services_menu._support, "run", run)

    assert services_menu.rescan("/usr/bin/pbs", "/bin/launchctl", "sudo", "501", "me")
    assert seen == [
        (
            "/bin/launchctl",
            "asuser",
            "501",
            "sudo",
            "-H",
            "-u",
            "me",
            "/usr/bin/pbs",
            "-update",
        )
    ]


def test_a_failed_rescan_is_reported_not_masked(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The caller warns; the rescan must say it failed."""

    class Completed:
        """The rescan that failed."""

        returncode = 1

    monkeypatch.setattr(services_menu._support, "run", lambda _argv: Completed())
    assert not services_menu.rescan(
        "/usr/bin/pbs", "/bin/launchctl", "sudo", "501", "me"
    )


def test_a_headless_host_skips_the_rescan_and_warns(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Nobody is logged in, so there is no session to rescan inside."""
    monkeypatch.setattr(services_menu, "refresh", lambda: None)
    monkeypatch.setattr(services_menu._support, "console_user", lambda: None)

    assert services_menu.run(("pbs", "launchctl", "sudo")) == 0
    assert "headless" in capsys.readouterr().err
