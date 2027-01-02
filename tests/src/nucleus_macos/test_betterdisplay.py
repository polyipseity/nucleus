"""Behavioural tests for the BetterDisplay helper, headless step, and heartbeat.

Each test drives the module with a canned process runner and asserts the argv it
would execute, so no display, app bundle, or launchd session is involved.
"""

import json
import subprocess
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

import pytest

from nucleus_macos import (
    _support,
    betterdisplay,
    configure_headless_display,
    heartbeat_betterdisplay,
)
from nucleus_svc import health_records
from tests.src.nucleus_macos._steps import Script, Sleeper, answer, executable

"""Public API of this test module (empty)."""
__all__ = ()

"""The tags a converged screen owns."""
_ONE_TAG = answer(("identifiers",), 0, '{"tagID":"11"}\n')

"""The five property reads of a screen on the declared specification."""
_SPEC = [
    answer(("hidpi",), 0, "on\n"),
    answer(("aspect",), 0, "16\n"),
    answer(("aspect",), 0, "10\n"),
    answer(("multiplier",), 0, "80\n"),
    answer(("resolution",), 0, "1280x800\n"),
]

"""A healthy probe."""
_HEALTHY = answer(("connected",), 0, "on,on\n")


@dataclass
class _Successes:
    """Record each health-record success write."""

    instances: list[str] = field(default_factory=list)


def _calls(script: Script, program: str) -> list[tuple[str, ...]]:
    """Return the calls that name ``program`` as their executable or verb."""
    return [
        call
        for call in script.calls
        if Path(call[0]).name == program or (len(call) > 1 and call[1] == program)
    ]


def test_probe_classifies_the_connected_value(monkeypatch: pytest.MonkeyPatch) -> None:
    """Healthy, anomaly, and missing are three distinct observations."""
    for stdout, returncode, state in (
        ("on,on", 0, "healthy"),
        ("on,on,on,on", 0, "anomaly"),
        ("off,on", 0, "anomaly"),
        ("Failed.", 1, "missing"),
        ("", 1, "missing"),
        ("", 0, "missing"),
    ):
        script = Script([answer(("connected",), returncode, stdout)])
        monkeypatch.setattr(_support, "run", script)
        observed = betterdisplay.probe()
        assert (observed.state, observed.observed) == (state, stdout.strip())
        assert script.calls == [
            (
                betterdisplay.BIN,
                "get",
                f"-name={betterdisplay.DISPLAY_NAME}",
                "-connected",
            )
        ]


def test_spec_matches_requires_every_declared_value(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A default screen matches, and one wrong property is enough to reject it."""
    script = Script(list(_SPEC))
    monkeypatch.setattr(_support, "run", script)
    assert betterdisplay.spec_matches()
    assert [call[3] for call in script.calls] == [
        "-virtualScreenHiDPI",
        "-aspectWidth",
        "-aspectHeight",
        "-multiplierStep",
        "-resolution",
    ]

    wrong = list(_SPEC)
    wrong[0] = answer(("hidpi",), 0, "off\n")
    monkeypatch.setattr(_support, "run", Script(wrong))
    assert not betterdisplay.spec_matches()

    empty = list(_SPEC)
    empty[4] = answer(("resolution",), 0, "\n")
    monkeypatch.setattr(_support, "run", Script(empty))
    assert not betterdisplay.spec_matches()


def test_converge_discards_every_tag_then_creates(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The recreate carries the declared spec after each owned tag is discarded."""
    script = Script(
        [
            answer(("identifiers",), 0, '{"tagID":"11"}\n{"tagID":"12"}\n'),
            answer(("discard",)),
            answer(("discard",)),
            answer(("create",)),
        ]
    )
    monkeypatch.setattr(_support, "run", script)
    assert betterdisplay.converge()
    assert script.calls == [
        (
            betterdisplay.BIN,
            "get",
            "-identifiers",
            f"-name={betterdisplay.DISPLAY_NAME}",
        ),
        (betterdisplay.BIN, "discard", "-tagID=11"),
        (betterdisplay.BIN, "discard", "-tagID=12"),
        (
            betterdisplay.BIN,
            "create",
            "-type=VirtualScreen",
            f"-virtualScreenName={betterdisplay.DISPLAY_NAME}",
            "-aspectWidth=16",
            "-aspectHeight=10",
            "-multiplierStep=80",
            "-virtualScreenHiDPI=on",
            "-connected=on",
        ),
    ]


def test_converge_stops_when_a_discard_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A rejected discard is reported and never followed by a create."""
    script = Script(
        [
            answer(("identifiers",), 0, '{"tagID":"21"}\n'),
            answer(("discard",), 1, "", "refused"),
        ]
    )
    monkeypatch.setattr(_support, "run", script)
    assert not betterdisplay.converge()
    assert _calls(script, "create") == []


def test_start_app_opens_in_the_background_then_waits(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The launcher runs once and the bounded poll decides the outcome."""
    sleeper = Sleeper()
    monkeypatch.setattr(betterdisplay.time, "sleep", sleeper)
    script = Script([answer(("open",)), answer(("pgrep",), 1), answer(("pgrep",), 0)])
    monkeypatch.setattr(_support, "run", script)
    assert betterdisplay.start_app()
    assert script.calls[0] == (betterdisplay.OPEN, "-g", "-a", betterdisplay.APP)
    assert sleeper.sleeps == [1]


def test_start_app_gives_up_after_the_timeout(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A process that never appears ends the poll instead of waiting forever."""
    monkeypatch.setattr(betterdisplay, "START_TIMEOUT", 2)
    sleeper = Sleeper()
    monkeypatch.setattr(betterdisplay.time, "sleep", sleeper)
    script = Script(
        [
            answer(("open",)),
            answer(("pgrep",), 1),
            answer(("pgrep",), 1),
            answer(("pgrep",), 1),
        ]
    )
    monkeypatch.setattr(_support, "run", script)
    assert not betterdisplay.start_app()
    assert sleeper.sleeps == [1, 1]


def test_verify_requires_a_healthy_single_matching_screen(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A healthy screen still has to be single and on the declared spec."""
    monkeypatch.setattr(_support, "run", Script([_HEALTHY, _ONE_TAG, *_SPEC]))
    assert betterdisplay.verify()

    monkeypatch.setattr(
        _support,
        "run",
        Script(
            [_HEALTHY, answer(("identifiers",), 0, '{"tagID":"1"}\n{"tagID":"2"}\n')]
        ),
    )
    assert not betterdisplay.verify()

    wrong = list(_SPEC)
    wrong[0] = answer(("hidpi",), 0, "off\n")
    monkeypatch.setattr(_support, "run", Script([_HEALTHY, _ONE_TAG, *wrong]))
    assert not betterdisplay.verify()


def test_headless_step_leaves_a_healthy_screen_alone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Nothing is discarded or created when the screen already matches."""
    binary = executable(tmp_path / "BetterDisplay")
    monkeypatch.setattr(betterdisplay, "BIN", str(binary))
    script = Script([answer(("pgrep",)), _HEALTHY, _ONE_TAG, *_SPEC])
    monkeypatch.setattr(_support, "run", script)
    assert configure_headless_display.run(()) == 0
    assert _calls(script, "discard") == []
    assert _calls(script, "create") == []


def test_headless_step_converges_drift_and_retries_the_verification(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A drifted spec is recreated, and one failed verification is retried."""
    binary = executable(tmp_path / "BetterDisplay")
    monkeypatch.setattr(betterdisplay, "BIN", str(binary))
    sleeper = Sleeper()
    monkeypatch.setattr(configure_headless_display.time, "sleep", sleeper)
    script = Script(
        [
            answer(("pgrep",)),
            _HEALTHY,
            _ONE_TAG,
            answer(("hidpi",), 0, "off\n"),
            _ONE_TAG,
            answer(("discard",)),
            answer(("create",)),
            answer(("connected",), 0, "off,on\n"),
            _HEALTHY,
            _ONE_TAG,
            *_SPEC,
        ]
    )
    monkeypatch.setattr(_support, "run", script)
    assert configure_headless_display.run(()) == 0
    assert len(_calls(script, "create")) == 1
    assert sleeper.sleeps == [2]


def test_headless_step_reports_a_failed_convergence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A create that fails ends the step instead of leaving a broken screen."""
    binary = executable(tmp_path / "BetterDisplay")
    monkeypatch.setattr(betterdisplay, "BIN", str(binary))
    script = Script(
        [
            answer(("pgrep",)),
            answer(("connected",), 1, "Failed.\n"),
            answer(("identifiers",), 1),
            answer(("create",), 1),
        ]
    )
    monkeypatch.setattr(_support, "run", script)
    assert _support.entry(configure_headless_display.run, ()) == 1
    assert "failed to converge" in capsys.readouterr().err


def test_headless_step_reports_a_verification_that_never_passes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Two failed verifications after a create are an error."""
    binary = executable(tmp_path / "BetterDisplay")
    monkeypatch.setattr(betterdisplay, "BIN", str(binary))
    monkeypatch.setattr(configure_headless_display.time, "sleep", Sleeper())
    anomaly = answer(("connected",), 0, "off,on\n")
    script = Script(
        [
            answer(("pgrep",)),
            anomaly,
            _ONE_TAG,
            _ONE_TAG,
            answer(("discard",)),
            answer(("create",)),
            anomaly,
            anomaly,
        ]
    )
    monkeypatch.setattr(_support, "run", script)
    assert _support.entry(configure_headless_display.run, ()) == 1
    assert "did not verify after converge" in capsys.readouterr().err


def test_headless_step_fails_when_the_app_cannot_start(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A process that never appears ends the step with a start failure."""
    binary = executable(tmp_path / "BetterDisplay")
    monkeypatch.setattr(betterdisplay, "BIN", str(binary))
    monkeypatch.setattr(betterdisplay, "START_TIMEOUT", 1)
    monkeypatch.setattr(configure_headless_display.time, "sleep", Sleeper())
    script = Script(
        [
            answer(("pgrep",), 1),
            answer(("open",)),
            answer(("pgrep",), 1),
            answer(("pgrep",), 1),
        ]
    )
    monkeypatch.setattr(_support, "run", script)
    assert _support.entry(configure_headless_display.run, ()) == 1
    assert "failed to start BetterDisplay" in capsys.readouterr().err


def test_headless_step_is_a_no_op_without_the_app(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A machine without BetterDisplay installs nothing and does nothing."""
    monkeypatch.setattr(betterdisplay, "BIN", str(tmp_path / "absent"))
    script = Script([])
    monkeypatch.setattr(_support, "run", script)
    assert configure_headless_display.run(()) == 0
    assert script.calls == []


def test_headless_step_rejects_an_argument() -> None:
    """The activation line carries no flags."""
    assert configure_headless_display.run(("extra",)) == 2


@pytest.fixture
def heartbeat_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Point the heartbeat's roots, host, and services document at ``tmp_path``."""
    monkeypatch.setattr(
        heartbeat_betterdisplay.context, "user_root", lambda: tmp_path / "user"
    )
    monkeypatch.setattr(
        heartbeat_betterdisplay.context, "system_root", lambda: tmp_path / "system"
    )
    monkeypatch.setattr(heartbeat_betterdisplay.context, "host_name", lambda: "MacBook")
    monkeypatch.setattr(
        heartbeat_betterdisplay.context,
        "services_document",
        lambda: {
            "betterdisplay-heartbeat": {
                "hosts": {
                    "MacBook": {
                        "type": "macos-launchctl",
                        "service": "local.betterdisplay-heartbeat",
                        "scope": "user",
                    }
                }
            }
        },
    )
    monkeypatch.setattr(
        heartbeat_betterdisplay.health_records,
        "boot_id",
        lambda **_kwargs: "boot-1",
    )
    return tmp_path


def _heartbeat(
    heartbeat_home: Path,
    monkeypatch: pytest.MonkeyPatch,
    answers: Sequence[subprocess.CompletedProcess[str]],
) -> tuple[Script, _Successes]:
    """Install a canned runner and success recorder against the heartbeat home."""
    del heartbeat_home
    script = Script(list(answers))
    successes = _Successes()
    monkeypatch.setattr(_support, "run", script)

    def record(_store: health_records.HealthStore, instance: str) -> None:
        """Record one success against its instance name."""
        successes.instances.append(instance)

    monkeypatch.setattr(health_records.HealthStore, "set_success", record)
    return script, successes


def test_heartbeat_records_idle_once_when_the_app_is_absent(
    heartbeat_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An absent app is idle, so one cycle records success and exits zero."""
    script, successes = _heartbeat(heartbeat_home, monkeypatch, [answer(("pgrep",), 1)])
    assert heartbeat_betterdisplay.run(("--once",)) == 0
    assert script.calls == [(betterdisplay.PGREP, "-x", "BetterDisplay")]
    assert successes.instances == [heartbeat_betterdisplay.INSTANCE]


def test_heartbeat_records_idle_once_and_keeps_polling(
    heartbeat_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Idle cycles record one success and keep polling for the app to appear."""
    _script, successes = _heartbeat(
        heartbeat_home,
        monkeypatch,
        [answer(("pgrep",), 1), answer(("pgrep",), 1)],
    )
    sleeper = Sleeper()
    monkeypatch.setattr(heartbeat_betterdisplay.time, "sleep", sleeper)
    with pytest.raises(AssertionError, match="unexpected call"):
        heartbeat_betterdisplay.run(())
    assert sleeper.sleeps == [
        heartbeat_betterdisplay.INTERVAL,
        heartbeat_betterdisplay.INTERVAL,
    ]
    assert successes.instances == [heartbeat_betterdisplay.INSTANCE]


def test_heartbeat_returns_one_when_a_running_app_disappears(
    heartbeat_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An app that was running and is gone is lost, so the loop reports a crash."""
    _script, successes = _heartbeat(
        heartbeat_home,
        monkeypatch,
        [answer(("pgrep",)), _HEALTHY, answer(("pgrep",), 1)],
    )
    sleeper = Sleeper()
    monkeypatch.setattr(heartbeat_betterdisplay.time, "sleep", sleeper)
    assert heartbeat_betterdisplay.run(()) == 1
    assert sleeper.sleeps == [heartbeat_betterdisplay.INTERVAL]
    assert successes.instances == [heartbeat_betterdisplay.INSTANCE]


def test_heartbeat_records_one_success_for_a_healthy_screen(
    heartbeat_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A healthy first cycle records success once and mutates nothing."""
    script, successes = _heartbeat(
        heartbeat_home,
        monkeypatch,
        [answer(("pgrep",)), _HEALTHY],
    )
    assert heartbeat_betterdisplay.run(("--once",)) == 0
    assert len(_calls(script, "discard")) == 0
    assert len(_calls(script, "create")) == 0
    assert successes.instances == [heartbeat_betterdisplay.INSTANCE]


def test_heartbeat_reports_an_anomaly_once(
    heartbeat_home: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """An unexpected connected value is a warning, not a convergence."""
    script, successes = _heartbeat(
        heartbeat_home,
        monkeypatch,
        [
            answer(("pgrep",)),
            answer(("connected",), 0, "on,on,on,on\n"),
        ],
    )
    assert heartbeat_betterdisplay.run(("--once",)) == 0
    assert len(_calls(script, "create")) == 0
    assert successes.instances == []
    assert (
        "headless display probe returned unexpected state: on,on,on,on"
        in capsys.readouterr().err
    )


def test_heartbeat_converges_a_missing_screen(
    heartbeat_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A missing screen is recreated and the success is recorded."""
    script, successes = _heartbeat(
        heartbeat_home,
        monkeypatch,
        [
            answer(("pgrep",)),
            answer(("connected",), 1, "Failed.\n"),
            _ONE_TAG,
            answer(("discard",)),
            answer(("create",)),
        ],
    )
    assert heartbeat_betterdisplay.run(("--once",)) == 0
    assert len(_calls(script, "create")) == 1
    assert successes.instances == [heartbeat_betterdisplay.INSTANCE]


def test_heartbeat_exits_when_convergence_fails(
    heartbeat_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A failed recreate is a crash, never a silent retry loop inside the tick."""
    _script, successes = _heartbeat(
        heartbeat_home,
        monkeypatch,
        [
            answer(("pgrep",)),
            answer(("connected",), 1, "Failed.\n"),
            answer(("identifiers",), 1),
            answer(("create",), 1),
        ],
    )
    assert heartbeat_betterdisplay.run(("--once",)) == 1
    assert successes.instances == []


def test_heartbeat_rejects_an_unknown_argument() -> None:
    """The only accepted argument is the single-cycle switch."""
    assert heartbeat_betterdisplay.run(("--twice",)) == 2


def test_health_records_is_the_service_owner() -> None:
    """The heartbeat writes through the shared owner, not a private file."""
    assert heartbeat_betterdisplay.health_records is health_records


def test_heartbeat_writes_user_scope_store(
    heartbeat_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The heartbeat resolves the user-scoped row and writes the USER store."""
    script = Script([answer(("pgrep",)), _HEALTHY])
    monkeypatch.setattr(_support, "run", script)

    assert heartbeat_betterdisplay.run(("--once",)) == 0

    record = (
        heartbeat_home
        / "user"
        / "state"
        / "service-stats"
        / "betterdisplay-heartbeat.json"
    )
    assert record.is_file()
    assert json.loads(record.read_text(encoding="utf-8"))["lastSuccess"] > 0
    assert not (heartbeat_home / "system" / "state").exists()
