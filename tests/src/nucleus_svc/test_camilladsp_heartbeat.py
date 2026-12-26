"""Decisions of ``camilladsp_heartbeat``: backends, loop states, and the push boundary.

Every host-specific reader is replaced at its seam, so this suite never touches
audio hardware: the platform is injected to select a backend, and each backend's
filtering is exercised through the helpers it owns. The resident loop runs against
a fake endpoint, so the three stopped states and the doubling backoff are observed
as waits rather than waited out.
"""

import dataclasses
import json
import re
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import override

import pytest
import yaml

from nucleus import Invocation
from nucleus.core import cli as core_cli
from nucleus.core.cli import Parsed
from nucleus_svc import camilladsp_heartbeat as heartbeat
from nucleus_svc import cli

"""Public API of this test module (empty)."""
__all__ = ()


@pytest.fixture(autouse=True)
def _isolated_state(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Give each test its own device state and forget the once-per-cause records.

    WHY both roots: the module reads ``XDG_STATE_HOME`` on POSIX and
    ``%LOCALAPPDATA%`` on Windows, so redirecting one left the Windows runner
    sharing a saved device and a device cache between tests.
    """
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    heartbeat._TOPOLOGY.clear()
    heartbeat._REFUSAL.clear()


def _config(
    path: Path,
    *,
    playback: str | None = None,
    capture: str | None = "BlackHole 2ch",
    loopback: bool = False,
) -> Path:
    """Write a CamillaDSP config whose devices are the names given."""
    lines = [
        "devices:",
        "  capture:",
        f"    device: {capture if capture is not None else 'null'}",
        f"    type: {'Wasapi' if loopback else 'CoreAudio'}",
    ]
    if loopback:
        lines.append("    loopback: true")
    lines.extend(
        [
            "  playback:",
            f"    device: {playback if playback is not None else 'null'}",
            "    type: CoreAudio",
            "  samplerate: 48000",
            "filters:",
            "  volume:",
            "    type: Volume",
            "pipeline: []",
        ]
    )
    path.write_text("\n".join(lines) + "\n")
    return path


def _playback_device(text: str) -> str | None:
    """Return the playback device of one config text."""
    config = yaml.safe_load(text) or {}
    devices = config.get("devices")
    if not isinstance(devices, dict):
        return None
    playback = devices.get("playback")
    if not isinstance(playback, dict):
        return None
    value = playback.get("device")
    return value if isinstance(value, str) else None


def _raising_default(error: OSError) -> Callable[[], str | None]:
    """Return a default-output reader that refuses with ``error``."""

    def _raise() -> str | None:
        """Raise the configured failure."""
        raise error

    return _raise


def _raising_available(error: OSError) -> Callable[[str], list[str] | None]:
    """Return a device enumerator that refuses with ``error``."""

    def _raise(_capture: str) -> list[str] | None:
        """Raise the configured failure."""
        raise error

    return _raise


@pytest.mark.parametrize(
    ("platform", "expected"),
    [
        ("darwin", "_macos_default_output"),
        ("win32", "_windows_default_output"),
        ("linux", "_linux_default_output"),
    ],
)
def test_the_default_output_reader_follows_the_platform(
    monkeypatch: pytest.MonkeyPatch, platform: str, expected: str
) -> None:
    """A host reads its own audio API, never another's."""
    monkeypatch.setattr(heartbeat, "sys", SimpleNamespace(platform=platform))
    assert heartbeat._default_output_backend() is getattr(heartbeat, expected)


@pytest.mark.parametrize(
    ("platform", "expected"),
    [
        ("darwin", "_macos_list_available"),
        ("win32", "_windows_list_available"),
        ("linux", "_linux_list_available"),
    ],
)
def test_the_device_list_reader_follows_the_platform(
    monkeypatch: pytest.MonkeyPatch, platform: str, expected: str
) -> None:
    """Enumeration and the default-output probe use the same host backend."""
    monkeypatch.setattr(heartbeat, "sys", SimpleNamespace(platform=platform))
    assert heartbeat._available_backend() is getattr(heartbeat, expected)


def test_a_refused_probe_is_a_timestamped_warning_and_no_device(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A broken audio service reads as unknown, never as a confident device."""
    monkeypatch.setattr(
        heartbeat, "_default_output_backend", lambda: _raising_default(OSError("busy"))
    )
    assert heartbeat.probe_default_output() is None
    line = capsys.readouterr().err
    assert "camilladsp-heartbeat: warning: default output probe failed: busy" in line


def test_a_refused_enumeration_is_unknown_not_empty(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A failed read is None, which the caller reports differently from no devices."""
    monkeypatch.setattr(
        heartbeat, "_available_backend", lambda: _raising_available(OSError("busy"))
    )
    assert heartbeat.list_available_devices("BlackHole 2ch") is None
    assert "device enumeration failed: busy" in capsys.readouterr().err


def test_macos_lists_only_output_capable_devices_and_drops_the_capture(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An input-only device is not a playback candidate, and neither is the capture."""
    monkeypatch.setattr(heartbeat, "_device_ids", lambda: [1, 2, 3, 4])
    monkeypatch.setattr(heartbeat, "_has_output", lambda device: device != 2)
    names = {1: "Speakers", 3: "Headphones", 4: "BlackHole 2ch"}
    monkeypatch.setattr(
        heartbeat, "_read_cfstring", lambda device, _selector: names.get(device)
    )
    assert heartbeat._macos_list_available("BlackHole 2ch") == [
        "Headphones",
        "Speakers",
    ]


def test_macos_treats_an_empty_hal_as_a_failed_enumeration(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """No devices at all is a failed read, because a null device must never be pushed."""
    monkeypatch.setattr(heartbeat, "_device_ids", list)
    assert heartbeat._macos_list_available("BlackHole 2ch") is None


"""One `aplay -l` report: a loopback card first, then two real cards."""
_APLAY = """\
**** List of PLAYBACK Hardware Devices ****
card 0: Loopback [Loopback], device 0: Loopback PCM [Loopback PCM]
card 1: PCH [HDA Intel PCH], device 0: ALC295 Analog [ALC295 Analog]
card 1: PCH [HDA Intel PCH], device 3: HDMI 0 [HDMI 0]
card 2: HDMI [HDA Intel HDMI], device 7: HDMI 1 [HDMI 1]
"""


def test_linux_skips_the_loopback_card_and_names_the_card_id(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A loopback is the capture side, and `CARD=` wants the id rather than the index."""
    monkeypatch.setattr(heartbeat, "_run", lambda _command: _APLAY)
    assert heartbeat._linux_default_output() == "hw:CARD=PCH,DEV=0"


def test_linux_excludes_the_capture_and_sorts_by_bytes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Every playback device but the capture, in a locale-independent order."""
    monkeypatch.setattr(heartbeat, "_run", lambda _command: _APLAY)
    assert heartbeat._linux_list_available("hw:CARD=PCH,DEV=0") == [
        "hw:CARD=HDMI,DEV=7",
        "hw:CARD=PCH,DEV=3",
    ]


def test_linux_reports_an_empty_success_when_no_device_is_left(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A successful read whose only device is the capture is not a failed read."""
    only_capture = (
        "**** List of PLAYBACK Hardware Devices ****\n"
        "card 1: PCH [HDA Intel PCH], device 0: ALC295 Analog [ALC295 Analog]\n"
    )
    monkeypatch.setattr(heartbeat, "_run", lambda _command: only_capture)
    assert heartbeat._linux_list_available("hw:CARD=PCH,DEV=0") == [], (
        "a working enumeration with nothing left is empty, not unknown"
    )


def test_linux_is_absent_when_aplay_is_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    """A host without aplay has no backend, not an empty device list."""
    monkeypatch.setattr(heartbeat.shutil, "which", lambda _name: None)
    assert heartbeat._linux_default_output() is None
    assert heartbeat._linux_list_available("hw:CARD=PCH,DEV=0") is None


def test_a_set_playback_device_is_returned_verbatim(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A config that already names its device is returned byte for byte."""
    config = _config(tmp_path / "config.yml", playback="USB DAC")
    original = config.read_text()
    monkeypatch.setattr(
        heartbeat, "probe_default_output", lambda: pytest.fail("probed a fixed device")
    )
    assert heartbeat.resolve_playback_device(config) == original
    assert heartbeat.target_playback_device(config) == "USB DAC"


def test_resolve_reads_the_config_once_and_keeps_the_parsed_config_in_sync(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A file changed between reads cannot desynchronize the text and parsed config."""
    config = _config(tmp_path / "config.yml")
    original = config.read_text()
    mutated = _config(tmp_path / "mutated.yml", playback="Injected").read_text()
    reads: list[Path] = []

    def _read_text(path: Path) -> str:
        """Return the original config first, then a mutated config for later reads."""
        reads.append(path)
        return original if len(reads) == 1 else mutated

    monkeypatch.setattr(Path, "read_text", _read_text)
    monkeypatch.setattr(heartbeat, "probe_default_output", lambda: "Speakers")
    monkeypatch.setattr(
        heartbeat, "list_available_devices", lambda _capture: ["Speakers", "Spare"]
    )
    resolved = heartbeat.resolve_playback_device(config)
    assert reads == [config]
    assert _playback_device(resolved) == "Speakers"


def test_a_set_playback_device_is_unaffected_by_a_later_file_change(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The original text comes from the same read as the parsed config."""
    config = _config(tmp_path / "config.yml", playback="USB DAC")
    original = config.read_text()
    mutated = _config(tmp_path / "mutated.yml").read_text()
    reads: list[Path] = []

    def _read_text(path: Path) -> str:
        """Return the original config first, then a mutated config for later reads."""
        reads.append(path)
        return original if len(reads) == 1 else mutated

    monkeypatch.setattr(Path, "read_text", _read_text)
    monkeypatch.setattr(heartbeat, "probe_default_output", lambda: "Speakers")
    monkeypatch.setattr(
        heartbeat, "list_available_devices", lambda _capture: ["Speakers"]
    )
    assert heartbeat.resolve_playback_device(config) == original
    assert reads == [config]


def test_the_system_default_wins_over_the_saved_device(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The live default output is the first resolution, ahead of the last device."""
    config = _config(tmp_path / "config.yml")
    heartbeat.save_last_device("Headphones")
    monkeypatch.setattr(heartbeat, "probe_default_output", lambda: "Speakers")
    assert heartbeat.target_playback_device(config) == "Speakers"
    assert heartbeat.load_last_device() == "Speakers"


def test_the_saved_device_is_used_while_still_available(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """With no system default, a known device beats an arbitrary first one."""
    config = _config(tmp_path / "config.yml")
    heartbeat.save_last_device("Speakers")
    monkeypatch.setattr(heartbeat, "probe_default_output", lambda: "BlackHole 2ch")
    monkeypatch.setattr(
        heartbeat,
        "list_available_devices",
        lambda _capture: ["Headphones", "Speakers"],
    )
    assert heartbeat.target_playback_device(config) == "Speakers"


def test_a_saved_device_that_is_gone_is_forgotten(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """An unplugged endpoint must not be pushed again from the state file."""
    config = _config(tmp_path / "config.yml")
    heartbeat.save_last_device("Unplugged")
    monkeypatch.setattr(heartbeat, "probe_default_output", lambda: "BlackHole 2ch")
    monkeypatch.setattr(
        heartbeat, "list_available_devices", lambda _capture: ["Headphones"]
    )
    assert heartbeat.target_playback_device(config) == "Headphones"
    assert heartbeat.load_last_device() == "Headphones"


def test_the_capture_device_is_never_selected(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """When the default is the capture, the resolver takes the next device."""
    config = _config(tmp_path / "config.yml")
    monkeypatch.setattr(heartbeat, "probe_default_output", lambda: "BlackHole 2ch")
    monkeypatch.setattr(
        heartbeat,
        "list_available_devices",
        lambda _capture: ["BlackHole 2ch", "Headphones"],
    )
    assert heartbeat.target_playback_device(config) == "Headphones"


def test_no_candidate_names_the_capture_exclusion(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Every enumerated device being the capture is not a failed read."""
    config = _config(tmp_path / "config.yml")
    original = config.read_text()
    monkeypatch.setattr(heartbeat, "probe_default_output", lambda: "BlackHole 2ch")
    monkeypatch.setattr(
        heartbeat, "list_available_devices", lambda _capture: ["BlackHole 2ch"]
    )
    assert heartbeat.resolve_playback_device(config) == original
    err = capsys.readouterr().err
    assert "every enumerated device is the capture endpoint" in err
    assert "cannot enumerate" not in err


def test_an_enumeration_failure_names_the_failed_read(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A broken audio service must not send the operator to the Sound topology."""
    config = _config(tmp_path / "config.yml")
    original = config.read_text()
    monkeypatch.setattr(heartbeat, "probe_default_output", lambda: "BlackHole 2ch")
    monkeypatch.setattr(heartbeat, "list_available_devices", lambda _capture: None)
    assert heartbeat.resolve_playback_device(config) == original
    err = capsys.readouterr().err
    assert "cannot enumerate playback devices" in err
    assert "second playback endpoint" not in err


def test_a_loopback_capture_takes_the_default_output_and_playback_avoids_it(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Loopback reads a render endpoint, so playback has to be a different one."""
    config = _config(tmp_path / "config.yml", capture=None, loopback=True)
    monkeypatch.setattr(heartbeat, "probe_default_output", lambda: "Speakers")
    monkeypatch.setattr(
        heartbeat,
        "list_available_devices",
        lambda _capture: ["Speakers", "Spare Output"],
    )
    assert heartbeat.capture_exclusion(config) == "Speakers"
    assert heartbeat.loopback_capture_device(config) == "Speakers"
    resolved = yaml.safe_load(heartbeat.resolve_playback_device(config)) or {}
    devices = resolved["devices"]
    assert devices["playback"]["device"] == "Spare Output"
    assert devices["capture"]["device"] == "Speakers"
    assert devices["capture"]["loopback"] is True


def test_a_loopback_capture_without_a_second_endpoint_is_left_unpatched(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """One render endpoint leaves nowhere to play, so the config is not rewritten."""
    config = _config(tmp_path / "config.yml", capture=None, loopback=True)
    original = config.read_text()
    monkeypatch.setattr(heartbeat, "probe_default_output", lambda: "Speakers")
    monkeypatch.setattr(
        heartbeat, "list_available_devices", lambda _capture: ["Speakers"]
    )
    assert heartbeat.resolve_playback_device(config) == original
    assert "second playback endpoint" in capsys.readouterr().err


def test_a_non_loopback_capture_is_not_rewritten(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A capture device is a capture-side name; writing a render endpoint would replace it."""
    config = _config(tmp_path / "config.yml", capture="Microphone")
    monkeypatch.setattr(heartbeat, "probe_default_output", lambda: "Speakers")
    resolved = heartbeat.resolve_playback_device(config)
    assert _playback_device(resolved) == "Speakers"
    parsed = yaml.safe_load(resolved) or {}
    assert parsed["devices"]["capture"]["device"] == "Microphone"


"""The skip predicate from the previous bash implementation, as one matrix."""
_NEEDS_PUSH = [
    ("Running", "Speakers", "Speakers", False, False),
    ("Running", "Headphones", "Speakers", False, True),
    ("Running", "Speakers", "Speakers", True, True),
    ("Running", "", "", False, False),
    ("Stopped", "", "Speakers", False, True),
    ("Paused", "Speakers", "Speakers", False, True),
]


@pytest.mark.parametrize(
    ("state", "live", "target", "changed", "expected"), _NEEDS_PUSH
)
def test_the_skip_decision(
    state: str, live: str, target: str, changed: bool, expected: bool
) -> None:
    """A running, matching, unchanged instance is the only skipped one."""
    assert heartbeat.needs_push(state, live, target, changed) is expected


def test_the_device_cache_reuses_until_the_capture_the_requirement_or_the_ttl(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The cache key is the capture, the TTL, and the required device, never a probe."""
    calls: list[str] = []

    def _enumerate(capture: str) -> list[str]:
        """Record one enumeration and answer two devices."""
        calls.append(capture)
        return ["Headphones", "Speakers"]

    monkeypatch.setattr(heartbeat, "list_available_devices", _enumerate)
    monkeypatch.setenv("CAMILLADSP_DEVICE_CACHE_TTL", "300")
    assert heartbeat.list_available_devices_cached("BlackHole 2ch") == [
        "Headphones",
        "Speakers",
    ]
    assert heartbeat.list_available_devices_cached("BlackHole 2ch") == [
        "Headphones",
        "Speakers",
    ]
    assert len(calls) == 1
    heartbeat.list_available_devices_cached("USB Mic")
    assert len(calls) == 2
    heartbeat.list_available_devices_cached("USB Mic", "HDMI")
    assert len(calls) == 3, "a required device missing from the cache re-reads"
    monkeypatch.setenv("CAMILLADSP_DEVICE_CACHE_TTL", "0")
    heartbeat.list_available_devices_cached("USB Mic")
    assert len(calls) == 4, "a zero TTL always re-reads"


def test_the_fingerprint_separates_playback_and_capture(
    tmp_path: Path,
) -> None:
    """Either resolved endpoint changing has to look like a config change."""
    config = _config(tmp_path / "config.yml")
    baseline = heartbeat.config_fingerprint(config, "Speakers", "BlackHole 2ch")
    assert (
        heartbeat.config_fingerprint(config, "Headphones", "BlackHole 2ch") != baseline
    )
    assert heartbeat.config_fingerprint(config, "Speakers", "USB Mic") != baseline


class _Endpoint(heartbeat.CamillaClient):
    """A websocket endpoint that records requests and answers one SetConfig result."""

    def __init__(self, result: str = "Ok") -> None:
        """Start with no requests and the configured result."""
        super().__init__(0)
        self.requests: list[dict[str, object]] = []
        self.result = result

    @override
    def request(self, payload: dict[str, object]) -> dict[str, object]:
        """Record one request and answer the configured SetConfig result."""
        self.requests.append(payload)
        return {"SetConfig": {"result": self.result}}


def test_push_refuses_an_unresolved_loopback_capture(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Nothing proves playback differs from an endpoint that was never resolved."""
    config = _config(tmp_path / "config.yml", capture=None, loopback=True)
    endpoint = _Endpoint()
    assert heartbeat.push_config(endpoint, config, "Spare Output", "") is False
    assert endpoint.requests == []
    assert "capture endpoint is unresolved" in capsys.readouterr().err


def test_push_refuses_playback_equal_to_the_capture(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A playback device equal to the capture endpoint would capture its own output."""
    config = _config(tmp_path / "config.yml", capture=None, loopback=True)
    endpoint = _Endpoint()
    assert (
        heartbeat.push_config(endpoint, config, "Spare Output", "Spare Output") is False
    )
    assert endpoint.requests == []
    assert "is also the capture endpoint" in capsys.readouterr().err


def test_a_refusal_is_logged_once_per_cause(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The resident loop repeats the cause every tick, so the line must not."""
    config = _config(tmp_path / "config.yml", capture=None, loopback=True)
    endpoint = _Endpoint()
    assert (
        heartbeat.push_config(endpoint, config, "Spare Output", "Spare Output") is False
    )
    assert capsys.readouterr().err != ""
    assert (
        heartbeat.push_config(endpoint, config, "Spare Output", "Spare Output") is False
    )
    assert capsys.readouterr().err == ""


def test_an_accepted_push_records_the_fingerprint(
    tmp_path: Path,
) -> None:
    """An accepted config is not pushed again while nothing drifts."""
    config = _config(tmp_path / "config.yml", capture=None, loopback=True)
    endpoint = _Endpoint()
    assert heartbeat.push_config(endpoint, config, "Spare Output", "Speakers") is True
    assert len(endpoint.requests) == 1
    text = endpoint.requests[0]["SetConfig"]
    assert isinstance(text, str)
    pushed = yaml.safe_load(text) or {}
    assert pushed["devices"]["playback"]["device"] == "Spare Output"
    assert pushed["devices"]["capture"]["device"] == "Speakers"
    assert heartbeat.config_changed(config, "Spare Output", "Speakers") is False


def test_a_rejected_push_invalidates_the_device_cache(
    tmp_path: Path,
) -> None:
    """A rejected config means the cached device is probably gone."""
    config = _config(tmp_path / "config.yml")
    endpoint = _Endpoint(result="Error")
    heartbeat.state_dir().mkdir(parents=True, exist_ok=True)
    cache, meta = heartbeat._cache_paths()
    cache.write_text("Speakers\n")
    meta.write_text("BlackHole 2ch\n0\n")
    assert heartbeat.push_config(endpoint, config, "Speakers", "BlackHole 2ch") is False
    assert not cache.exists()
    assert not meta.exists()


@dataclasses.dataclass
class _Replies:
    """The answers one simulated heartbeat run gives."""

    up: bool = False
    state: str = "Stopped"
    live: str = ""
    result: str = "Ok"


@dataclasses.dataclass
class _Trace:
    """What the simulated loop asked, pushed, and waited."""

    calls: list[str]
    pushes: list[str]
    waits: list[float]
    probes: int = 0


class _StopLoop(Exception):
    """End the otherwise infinite loop once the requested ticks have elapsed."""


def _drive(
    monkeypatch: pytest.MonkeyPatch,
    config: Path,
    *,
    ticks: int,
    replies: _Replies,
    toggles: tuple[bool, bool] = (True, True),
    on_tick: Callable[[], None] | None = None,
) -> _Trace:
    """Run the loop for ``ticks`` waits against a fake endpoint."""
    trace = _Trace(calls=[], pushes=[], waits=[])

    class _Client:
        """The websocket client the loop talks to, recording every request."""

        def __init__(self, port: int) -> None:
            """Keep the port so a failed assertion names the connection."""
            self.port = port

        def endpoint_up(self) -> bool:
            """Answer the cheap TCP check, counting it as a probe."""
            trace.probes += 1
            return replies.up

        def reset(self) -> None:
            """Record the reset the loop asks for."""
            trace.calls.append("reset")

        def request(self, payload: dict[str, object]) -> dict[str, object]:
            """Answer one protocol request from the canned replies."""
            key = next(iter(payload))
            trace.calls.append(key)
            if key == "SetConfig":
                trace.pushes.append(str(payload["SetConfig"]))
                return {"SetConfig": {"result": replies.result}}
            if key == "GetState":
                return {"GetState": {"value": replies.state}}
            return {"GetConfig": {"value": replies.live}}

    def _sleep(seconds: float) -> None:
        """Record one wait, run the tick hook, and stop once the budget is spent."""
        trace.waits.append(seconds)
        if on_tick is not None:
            on_tick()
        if len(trace.waits) >= ticks:
            raise _StopLoop

    monkeypatch.setattr(heartbeat, "CamillaClient", _Client)
    monkeypatch.setattr(heartbeat, "read_toggles", lambda: toggles)
    monkeypatch.setattr(heartbeat.time, "sleep", _sleep)
    with pytest.raises(_StopLoop):
        heartbeat.run(1234, config)
    return trace


def _selection_records(capsys: pytest.CaptureFixture[str]) -> list[str]:
    """The `device_selection` lines the loop wrote to its log."""
    return [
        line
        for line in capsys.readouterr().err.splitlines()
        if "device_selection" in line
    ]


def test_an_absent_endpoint_costs_no_probe_and_waits_its_own_cadence(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A dead endpoint must not touch the audio backend."""
    config = _config(tmp_path / "config.yml")
    monkeypatch.setattr(
        heartbeat, "probe_default_output", lambda: pytest.fail("probed on absent")
    )
    monkeypatch.setattr(
        heartbeat, "list_available_devices", lambda _capture: pytest.fail("listed")
    )
    trace = _drive(monkeypatch, config, ticks=3, replies=_Replies(up=False))
    assert trace.calls == ["reset", "reset", "reset"]
    assert trace.waits == [heartbeat.ABSENT_SLEEP] * 3


def test_a_connected_stopped_instance_receives_the_resolved_config(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Not Running is a push state, even when the device already matches."""
    config = _config(tmp_path / "config.yml")
    monkeypatch.setattr(heartbeat, "probe_default_output", lambda: "Speakers")
    monkeypatch.setattr(
        heartbeat, "list_available_devices", lambda _capture: ["Speakers", "Spare"]
    )
    trace = _drive(
        monkeypatch, config, ticks=2, replies=_Replies(up=True, state="Stopped")
    )
    assert trace.pushes
    assert "Speakers" in trace.pushes[0]
    assert trace.waits == [heartbeat.BASE_SLEEP, heartbeat.BASE_SLEEP]


def test_a_running_matching_instance_skips_the_push(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A running instance on the target with a recorded push is left alone."""
    config = _config(tmp_path / "config.yml")
    monkeypatch.setattr(heartbeat, "probe_default_output", lambda: "Speakers")
    monkeypatch.setattr(
        heartbeat, "list_available_devices", lambda _capture: ["Speakers", "Spare"]
    )
    target = heartbeat.target_playback_device(config)
    capture = heartbeat.capture_exclusion(config)
    heartbeat.record_push(heartbeat.config_fingerprint(config, target, capture))
    live = (
        "devices:\n"
        "  capture:\n    device: BlackHole 2ch\n"
        f"  playback:\n    device: {target}\n"
    )
    trace = _drive(
        monkeypatch,
        config,
        ticks=2,
        replies=_Replies(up=True, state="Running", live=live),
    )
    assert trace.calls == ["GetState", "GetConfig"] * 2
    assert trace.pushes == []
    assert trace.waits == [heartbeat.BASE_SLEEP, heartbeat.BASE_SLEEP]


def test_a_running_drifted_device_is_pushed_back(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A live device that no longer matches the target is a push state."""
    config = _config(tmp_path / "config.yml")
    monkeypatch.setattr(heartbeat, "probe_default_output", lambda: "Speakers")
    monkeypatch.setattr(
        heartbeat, "list_available_devices", lambda _capture: ["Speakers", "Spare"]
    )
    target = heartbeat.target_playback_device(config)
    capture = heartbeat.capture_exclusion(config)
    heartbeat.record_push(heartbeat.config_fingerprint(config, target, capture))
    live = (
        "devices:\n"
        "  capture:\n    device: BlackHole 2ch\n"
        "  playback:\n    device: Unplugged\n"
    )
    trace = _drive(
        monkeypatch,
        config,
        ticks=1,
        replies=_Replies(up=True, state="Running", live=live),
    )
    assert trace.pushes
    assert "Unplugged" not in trace.pushes[0]


def test_a_refused_push_doubles_the_wait_up_to_the_cap(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Failure doubles from the base wait and never exceeds the maximum."""
    config = _config(tmp_path / "config.yml")
    monkeypatch.setattr(heartbeat, "probe_default_output", lambda: "Speakers")
    monkeypatch.setattr(
        heartbeat, "list_available_devices", lambda _capture: ["Speakers", "Spare"]
    )
    trace = _drive(
        monkeypatch,
        config,
        ticks=7,
        replies=_Replies(up=True, state="Stopped", result="Error"),
    )
    assert trace.waits == [10, 20, 40, 80, 160, 300, 300]
    assert len(trace.pushes) == 7


def test_both_toggles_off_keep_the_loop_alive_without_binding(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The websocket API stays up for camillagui while no device is opened."""
    config = _config(tmp_path / "config.yml")
    trace = _drive(
        monkeypatch,
        config,
        ticks=2,
        replies=_Replies(up=True),
        toggles=(False, True),
    )
    assert trace.probes == 0
    assert trace.calls == []
    assert trace.waits == [heartbeat.BASE_SLEEP, heartbeat.BASE_SLEEP]


def test_a_config_read_error_warns_and_resets_the_tick(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A config read failure takes the single reset/warn path and keeps the loop alive."""
    config = _config(tmp_path / "config.yml")
    original_read_text = Path.read_text

    def _read_text(path: Path) -> str:
        """Refuse only the heartbeat config, leaving every other read intact."""
        if path == config:
            raise OSError("config unreadable")
        return original_read_text(path)

    monkeypatch.setattr(Path, "read_text", _read_text)
    trace = _drive(monkeypatch, config, ticks=1, replies=_Replies(up=True))
    err = capsys.readouterr().err
    assert trace.calls == ["GetState", "reset"]
    assert err.count("tick failed: config unreadable") == 1
    assert trace.waits == [10]


@pytest.mark.parametrize(
    "error",
    [ValueError("bad tick"), json.JSONDecodeError("bad json", "doc", 0)],
    ids=["value-error", "json-decode-error"],
)
def test_a_json_or_value_error_warns_and_resets_the_tick(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    error: ValueError,
) -> None:
    """The remaining exception branch catches both and resets once."""
    config = _config(tmp_path / "config.yml")

    def _raise() -> str | None:
        """Fail the default-output probe with the configured error."""
        raise error

    monkeypatch.setattr(heartbeat, "probe_default_output", _raise)
    trace = _drive(monkeypatch, config, ticks=1, replies=_Replies(up=True))
    err = capsys.readouterr().err
    assert trace.calls == ["GetState", "reset"]
    assert err.count(f"tick failed: {error}") == 1
    assert trace.waits == [10]


def _parsed(*arguments: str) -> Parsed:
    """Parse one heartbeat route through the production ``nucleus svc`` grammar."""
    return core_cli.parse(
        cli.COMMAND_SPEC,
        ("daemon", "camilladsp-heartbeat", *arguments),
        allow_hidden=True,
    )


def test_the_flags_default_to_the_configured_port_and_config() -> None:
    """The task passes nothing and gets the declared port and config path."""
    port, config = heartbeat._options(_parsed())
    assert port == heartbeat.DEFAULT_PORT
    assert config == heartbeat.DEFAULT_CONFIG


def test_the_flags_override_the_port_and_config() -> None:
    """Every flag is honoured."""
    port, config = heartbeat._options(
        _parsed("--port", "4321", "--config", "/tmp/custom.yml")
    )
    assert port == 4321
    assert config == Path("/tmp/custom.yml")


def test_an_unknown_probe_flag_is_rejected(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """An operator who passes --probe gets the shared unknown-option error."""
    assert not hasattr(heartbeat, "probe")
    assert (
        cli.main(
            Invocation(
                "svc",
                ("daemon", "camilladsp-heartbeat", "--probe"),
                frozenset(),
                {},
            )
        )
        == 2
    )
    error = capsys.readouterr().err
    assert "unknown option '--probe'" in error
    assert "usage: nucleus svc daemon camilladsp-heartbeat" in error


def test_the_selection_record_carries_the_decision_at_startup(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The selection record is written to the daemon's log at startup."""
    config = _config(tmp_path / "config.yml")
    monkeypatch.setattr(heartbeat, "probe_default_output", lambda: "Speakers")
    monkeypatch.setattr(
        heartbeat, "list_available_devices", lambda _capture: ["Speakers", "Spare"]
    )
    _drive(monkeypatch, config, ticks=1, replies=_Replies(up=True, state="Running"))
    records = _selection_records(capsys)
    assert len(records) == 1
    assert f"config={config}" in records[0]
    assert "capture=BlackHole 2ch" in records[0]
    assert "default_output=Speakers" in records[0]
    assert "target_available=yes" in records[0]
    assert "target=Speakers" in records[0]


def test_the_selection_record_repeats_only_when_the_decision_changes(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """An unchanged decision logs nothing new, not even when the raw default flips."""
    config = _config(tmp_path / "config.yml")
    default = {"name": "Speakers"}
    ticks = {"count": 0}

    def _next_tick() -> None:
        """Flip the default to the capture endpoint, then to a new device."""
        ticks["count"] += 1
        if ticks["count"] == 2:
            default["name"] = "BlackHole 2ch"
        if ticks["count"] == 3:
            default["name"] = "Headphones"

    monkeypatch.setattr(heartbeat, "probe_default_output", lambda: default["name"])
    monkeypatch.setattr(
        heartbeat,
        "list_available_devices",
        lambda _capture: ["Speakers", "Headphones"],
    )
    _drive(
        monkeypatch,
        config,
        ticks=4,
        replies=_Replies(up=True, state="Running"),
        on_tick=_next_tick,
    )
    records = _selection_records(capsys)
    assert len(records) == 2
    assert "target=Speakers" in records[0]
    assert "target=Headphones" in records[1]


def test_a_warning_line_carries_its_own_timestamp(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """An untimestamped line cannot be told apart from a months-old failure."""
    heartbeat._warn("tick failed: boom")
    line = capsys.readouterr().err.strip()
    assert re.match(
        r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d camilladsp-heartbeat: warning: "
        r"tick failed: boom$",
        line,
    ), line
