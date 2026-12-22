"""Behavioural tests for the display-resolution and nightlight steps.

Each test feeds a canned ``displayplacer`` or ``nightlight`` result and asserts
the argv the step would run, so no display and no Night Shift session is needed.
"""

import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path

import pytest

from nucleus_macos import _support, display_resolutions, install_nightlight
from tests.src.nucleus_macos._steps import Script, Sleeper, answer, executable

"""Public API of this test module (empty)."""
__all__ = ()

"""The macOS display tools this suite drives, which only macOS has.

WHY: the step sets a display mode through ``displayplacer`` and ``betterdisplaycli``
in ``/opt/homebrew/bin``, and it enters the console session through ``launchctl``.
None of them exists on another host.
"""
pytestmark = pytest.mark.skipif(
    sys.platform != "darwin",
    reason="the step drives displayplacer and betterdisplaycli",
)


@pytest.fixture(autouse=True)
def _installed_tools(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Install a stand-in for each Homebrew tool the steps look for.

    WHY: both steps return early when their tool is absent, so the suite would
    record no call at all. A bare macOS runner has neither tool installed, and the
    tests prove the argv the step builds rather than the presence of the install.
    """
    monkeypatch.setattr(
        display_resolutions,
        "DISPLAYPLACER",
        str(executable(tmp_path / "displayplacer")),
    )
    monkeypatch.setattr(
        install_nightlight, "NIGHTLIGHT", str(executable(tmp_path / "nightlight"))
    )


"""A console session the steps must run their GUI commands inside."""
_CONSOLE = _support.ConsoleUser("501", "someone")

"""A listing whose built-in screen is not HiDPI, with one matching external."""
_LISTING = """\
Persistent screen id: MAC-1
Type: MacBook built in screen
  mode 1: res:1512x982 scaling:off refreshrate:120
  mode 4: res:1512x982 scaling:off refreshrate:60 <-- current mode
Persistent screen id: EXT-1
Type: External
Serial: EXT-SERIAL
  mode 1: res:1920x1080 scaling:off
  mode 2: res:1512x900 scaling:off
  mode 3: res:1280x720 scaling:off
Persistent screen id: 4A560A93-4311-4F80-A757-F69D8BE2A082
Type: External
Serial: s2865085837
  mode 1: res:1920x900 scaling:off
"""

"""A listing whose built-in screen is HiDPI, so only HiDPI modes may match."""
_HIDPI_LISTING = """\
Persistent screen id: MAC-1
Type: MacBook built in screen
  mode 4: res:1512x982 scaling:on <-- current mode
Persistent screen id: EXT-1
Type: External
  mode 1: res:1512x900 scaling:off
  mode 2: res:1920x900 scaling:on
"""

"""A listing where mode four is not yet current."""
_DRIFTED_LISTING = """\
Persistent screen id: MAC-1
Type: MacBook built in screen
  mode 2: res:1512x982 scaling:on <-- current mode
  mode 4: res:1512x900 scaling:on
"""

"""The settled listing the step reads after applying a primary mode."""
_SETTLED_LISTING = """\
Persistent screen id: MAC-1
Type: MacBook built in screen
  mode 4: res:1512x900 scaling:on <-- current mode
"""


def console_user(monkeypatch: pytest.MonkeyPatch) -> None:
    """Pretend a GUI session is logged in for the duration of one test."""
    monkeypatch.setattr(_support, "console_user", lambda: _CONSOLE)


def _listing(text: str, returncode: int = 0) -> subprocess.CompletedProcess[str]:
    """Build one canned ``displayplacer list`` result."""
    return answer(("list",), returncode, text)


def _script(
    monkeypatch: pytest.MonkeyPatch,
    answers: Sequence[subprocess.CompletedProcess[str]],
) -> Script:
    """Install a canned process runner and return its call log."""
    script = Script(list(answers))
    monkeypatch.setattr(_support, "run", script)
    return script


def test_display_resolutions_matches_the_best_external_mode(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The shortest mode at least as wide as the target is applied in session."""
    console_user(monkeypatch)
    script = _script(monkeypatch, [_listing(_LISTING), answer(("apply",))])
    assert display_resolutions.run(()) == 0
    assert script.calls == [
        (display_resolutions.DISPLAYPLACER, "list"),
        (
            _support.LAUNCHCTL,
            "asuser",
            "501",
            display_resolutions.DISPLAYPLACER,
            "id:EXT-1 res:1512x900 scaling:off",
        ),
    ]


def test_display_resolutions_keeps_only_hidpi_modes_when_the_target_is_hidpi(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A HiDPI primary never gets a non-HiDPI external mode."""
    console_user(monkeypatch)
    script = _script(monkeypatch, [_listing(_HIDPI_LISTING), answer(("apply",))])
    assert display_resolutions.run(()) == 0
    assert script.calls[1:] == [
        (
            _support.LAUNCHCTL,
            "asuser",
            "501",
            display_resolutions.DISPLAYPLACER,
            "id:EXT-1 res:1920x900 scaling:on",
        )
    ]


def test_display_resolutions_applies_mode_four_then_rereads(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A non-current mode four is applied first, then the listing is read again."""
    console_user(monkeypatch)
    sleeper = Sleeper()
    monkeypatch.setattr(display_resolutions.time, "sleep", sleeper)
    script = _script(
        monkeypatch,
        [_listing(_DRIFTED_LISTING), answer(("apply",)), _listing(_SETTLED_LISTING)],
    )
    assert display_resolutions.run(()) == 0
    assert script.calls == [
        (display_resolutions.DISPLAYPLACER, "list"),
        (
            _support.LAUNCHCTL,
            "asuser",
            "501",
            display_resolutions.DISPLAYPLACER,
            "id:MAC-1 res:1512x900 scaling:on",
        ),
        (display_resolutions.DISPLAYPLACER, "list"),
    ]
    assert sleeper.sleeps == [1]


def test_display_resolutions_warns_when_an_apply_fails(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A rejected apply is a warning, because the next GUI activation retries."""
    console_user(monkeypatch)
    _script(monkeypatch, [_listing(_LISTING), answer(("apply",), 1, "", "refused")])
    assert display_resolutions.run(()) == 0
    assert "failed to apply mode" in capsys.readouterr().err


def test_display_resolutions_runs_directly_without_a_session(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A headless apply attempts the mode itself instead of skipping it."""
    monkeypatch.setattr(_support, "console_user", lambda: None)
    script = _script(monkeypatch, [_listing(_LISTING), answer(("apply",))])
    assert display_resolutions.run(()) == 0
    assert script.calls[1] == (
        display_resolutions.DISPLAYPLACER,
        "id:EXT-1 res:1512x900 scaling:off",
    )


def test_display_resolutions_is_a_no_op_without_the_tool(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A machine without displayplacer converges nothing."""
    monkeypatch.setattr(display_resolutions, "DISPLAYPLACER", str(tmp_path / "absent"))
    script = _script(monkeypatch, [])
    assert display_resolutions.run(()) == 0
    assert script.calls == []


def test_display_resolutions_fails_when_the_listing_fails(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """An unreadable display list is an error, not an empty inventory."""
    binary = executable(tmp_path / "displayplacer")
    monkeypatch.setattr(display_resolutions, "DISPLAYPLACER", str(binary))
    _script(monkeypatch, [_listing("", 1)])
    assert _support.entry(display_resolutions.run, ()) == 1
    assert "failed to list displays" in capsys.readouterr().err


def test_display_resolutions_rejects_an_argument() -> None:
    """The activation line carries no flags."""
    assert display_resolutions.run(("extra",)) == 2


def test_nightlight_configures_the_schedule_and_the_night_state(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A night-time activation sets the schedule, the temperature, and on."""
    binary = executable(tmp_path / "nightlight")
    monkeypatch.setattr(install_nightlight, "NIGHTLIGHT", str(binary))
    console_user(monkeypatch)
    monkeypatch.setattr(install_nightlight, "_current_hour", lambda: 20)
    script = _script(
        monkeypatch,
        [answer(("schedule",)), answer(("temp",), 0, "50\n"), answer(("on",))],
    )
    assert install_nightlight.run(()) == 0
    assert script.calls == [
        (
            _support.LAUNCHCTL,
            "asuser",
            "501",
            str(binary),
            "schedule",
            "start",
        ),
        (str(binary), "temp"),
        (_support.LAUNCHCTL, "asuser", "501", str(binary), "on"),
    ]


def test_nightlight_sets_a_drifted_temperature_and_turns_off_by_day(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A different temperature is written, and daytime turns the filter off."""
    binary = executable(tmp_path / "nightlight")
    monkeypatch.setattr(install_nightlight, "NIGHTLIGHT", str(binary))
    console_user(monkeypatch)
    monkeypatch.setattr(install_nightlight, "_current_hour", lambda: 12)
    script = _script(
        monkeypatch,
        [
            answer(("schedule",)),
            answer(("temp",), 0, "70\n"),
            answer(("temp",)),
            answer(("off",)),
        ],
    )
    assert install_nightlight.run(()) == 0
    assert script.calls[2:] == [
        (_support.LAUNCHCTL, "asuser", "501", str(binary), "temp", "50"),
        (_support.LAUNCHCTL, "asuser", "501", str(binary), "off"),
    ]


def test_nightlight_treats_an_unreadable_temperature_as_drift(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A headless read failure still applies the declared temperature."""
    binary = executable(tmp_path / "nightlight")
    monkeypatch.setattr(install_nightlight, "NIGHTLIGHT", str(binary))
    console_user(monkeypatch)
    monkeypatch.setattr(install_nightlight, "_current_hour", lambda: 20)
    script = _script(
        monkeypatch,
        [
            answer(("schedule",)),
            answer(("temp",), 1),
            answer(("temp",)),
            answer(("on",)),
        ],
    )
    assert install_nightlight.run(()) == 0
    assert script.calls[-2] == (
        _support.LAUNCHCTL,
        "asuser",
        "501",
        str(binary),
        "temp",
        "50",
    )


def test_nightlight_warns_but_continues_when_the_schedule_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Each nightlight operation warns on failure and none aborts the step."""
    binary = executable(tmp_path / "nightlight")
    monkeypatch.setattr(install_nightlight, "NIGHTLIGHT", str(binary))
    console_user(monkeypatch)
    monkeypatch.setattr(install_nightlight, "_current_hour", lambda: 20)
    _script(
        monkeypatch,
        [
            answer(("schedule",), 1, "", "refused"),
            answer(("temp",), 0, "50\n"),
            answer(("on",), 1, "", "refused"),
        ],
    )
    assert install_nightlight.run(()) == 0
    stderr = capsys.readouterr().err
    assert "failed to configure Nightlight schedule." in stderr
    assert "failed to enable Nightlight." in stderr


def test_nightlight_runs_directly_without_a_session(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A headless activation attempts the command itself."""
    binary = executable(tmp_path / "nightlight")
    monkeypatch.setattr(install_nightlight, "NIGHTLIGHT", str(binary))
    monkeypatch.setattr(_support, "console_user", lambda: None)
    monkeypatch.setattr(install_nightlight, "_current_hour", lambda: 20)
    script = _script(
        monkeypatch,
        [answer(("schedule",)), answer(("temp",), 0, "50\n"), answer(("on",))],
    )
    assert install_nightlight.run(()) == 0
    assert script.calls[-1] == (str(binary), "on")


def test_nightlight_is_a_no_op_without_the_tool(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A machine without nightlight installs nothing and applies nothing."""
    monkeypatch.setattr(install_nightlight, "NIGHTLIGHT", str(tmp_path / "absent"))
    script = _script(monkeypatch, [])
    assert install_nightlight.run(()) == 0
    assert script.calls == []


def test_night_window_covers_the_declared_schedule() -> None:
    """18:00 through 05:59 is night, and 06:00 through 17:59 is day."""
    assert install_nightlight._night_time(18)
    assert install_nightlight._night_time(23)
    assert install_nightlight._night_time(0)
    assert install_nightlight._night_time(5)
    assert not install_nightlight._night_time(6)
    assert not install_nightlight._night_time(17)
