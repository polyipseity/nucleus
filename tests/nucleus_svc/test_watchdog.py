"""The watchdog's rule table, applied to scripted health records.

The rules and their order are shared policy across hosts, so these assert the
order rather than each rule in isolation: a block must win over a revival, and
a not-loaded record must not be started.
"""

import sys
from pathlib import Path

import pytest

from nucleus_svc import health_records, watchdog

"""Public API of this test module."""
__all__: tuple[str, ...] = ()

"""A native service entry the adapter resolves."""
_NATIVE = {"type": "windows-native", "service": "nucleus-redis"}

"""A timer entry, which is probed but never started when idle."""
_TIMER = {
    "type": "windows-schtask",
    "taskPath": "\\nucleus\\sccache-gc",
    "firing": "timer",
}


class _Adapter:
    """A supervisor whose answers a test scripts, recording every call."""

    def __init__(
        self,
        *,
        enabled: bool = True,
        live: bool = False,
        generation: int = 1,
        last_exit: int = 0,
        repair: object = None,
    ) -> None:
        """Keep the scripted answers and start with no calls recorded."""
        self.kind = "scm"
        self.enabled_answer = enabled
        self.live_answer = live
        self.generation_answer = generation
        self.last_exit_answer = last_exit
        self.calls: list[tuple[str, str]] = []
        self.repair_error = repair

    def enabled(self, target: str) -> bool:
        """Return the scripted enable answer."""
        self.calls.append(("enabled", target))
        return self.enabled_answer

    def live(self, target: str) -> bool:
        """Return the scripted liveness answer."""
        self.calls.append(("live", target))
        return self.live_answer

    def generation(self, target: str) -> int:
        """Return the scripted generation token."""
        return self.generation_answer

    def last_exit(self, target: str) -> int:
        """Return the scripted last exit status."""
        return self.last_exit_answer

    def start(self, target: str) -> None:
        """Record a start."""
        self.calls.append(("start", target))

    def stop(self, target: str) -> None:
        """Record a stop."""
        self.calls.append(("stop", target))

    def repair(self, target: str) -> None:
        """Record a repair, raising the scripted error when one is set."""
        self.calls.append(("repair", target))
        if isinstance(self.repair_error, Exception):
            raise self.repair_error


@pytest.fixture()
def store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Point the health store at a temporary directory."""
    monkeypatch.setattr(health_records, "state_dir", lambda: tmp_path)
    return tmp_path


@pytest.fixture()
def adapters(monkeypatch: pytest.MonkeyPatch) -> dict[str, _Adapter]:
    """Install one scripted adapter for every Windows service type."""
    adapter = _Adapter()
    monkeypatch.setattr(
        watchdog, "_ADAPTERS", {"windows-native": adapter, "windows-schtask": adapter}
    )
    return {"adapter": adapter}


def test_disabled_service_is_left_alone(
    store: Path, adapters: dict[str, _Adapter]
) -> None:
    """Rule 1: a service the machine does not enable is not ours to start."""
    adapter = adapters["adapter"]
    adapter.enabled_answer = False

    decision = watchdog.test_instance(
        "redis", "nucleus-redis", is_configured=False, host_entry=_NATIVE
    )

    assert decision == "user-disabled"
    assert ("start", "nucleus-redis") not in adapter.calls


def test_blocked_record_beats_revival(
    store: Path, adapters: dict[str, _Adapter]
) -> None:
    """Rule 2 before Rule 4: a blocked record is reported, never restarted."""
    adapter = adapters["adapter"]
    adapter.live_answer = False
    health_records.initialize("redis")
    health_records.set_blocked("redis", "crash-loop", "restart-loop")

    decision = watchdog.test_instance(
        "redis", "nucleus-redis", is_configured=False, host_entry=_NATIVE
    )

    assert decision == "blocked"
    assert ("start", "nucleus-redis") not in adapter.calls


def test_not_loaded_record_is_not_started(
    store: Path, adapters: dict[str, _Adapter]
) -> None:
    """Rule 4b: only nucleus apply re-arms a not-loaded record."""
    adapter = adapters["adapter"]
    adapter.live_answer = False
    health_records.initialize("redis")
    health_records.set_field("redis", "state", "not-loaded")

    decision = watchdog.test_instance(
        "redis", "nucleus-redis", is_configured=False, host_entry=_NATIVE
    )

    assert decision == "not-loaded"
    assert ("start", "nucleus-redis") not in adapter.calls


def test_not_running_service_is_started(
    store: Path, adapters: dict[str, _Adapter]
) -> None:
    """Rule 4: a live machine with a stopped service takes the one revival path."""
    adapter = adapters["adapter"]
    adapter.live_answer = False

    decision = watchdog.test_instance(
        "redis", "nucleus-redis", is_configured=False, host_entry=_NATIVE
    )

    assert decision == "started"
    assert ("start", "nucleus-redis") in adapter.calls


def test_idle_timer_is_probed_but_not_started(
    store: Path, adapters: dict[str, _Adapter]
) -> None:
    """A timer job is never started by the watchdog when it is idle."""
    adapter = adapters["adapter"]
    adapter.live_answer = False

    decision = watchdog.test_instance(
        "sccache-gc", "\\nucleus\\sccache-gc", is_configured=True, host_entry=_TIMER
    )

    assert decision == "timer-idle"
    assert ("start", "\\nucleus\\sccache-gc") not in adapter.calls


def test_ex_config_repairs_in_place(store: Path, adapters: dict[str, _Adapter]) -> None:
    """Rule 5: a broken configuration is repaired rather than restarted."""
    adapter = adapters["adapter"]
    adapter.live_answer = True
    adapter.last_exit_answer = watchdog.EX_CONFIG

    decision = watchdog.test_instance(
        "redis", "nucleus-redis", is_configured=False, host_entry=_NATIVE
    )

    assert decision == "repaired-config"
    assert ("repair", "nucleus-redis") in adapter.calls
    assert ("start", "nucleus-redis") not in adapter.calls


def test_failed_probe_repairs_in_place(
    store: Path, adapters: dict[str, _Adapter]
) -> None:
    """Rule 6: a supervisor-live service failing its probe is wedged, so repair."""
    adapter = adapters["adapter"]
    adapter.live_answer = True

    decision = watchdog.test_instance(
        "redis",
        "nucleus-redis",
        is_configured=False,
        host_entry=_NATIVE,
        endpoint={"host": "127.0.0.1", "port": 6379, "protocol": "tcp"},
        probe=lambda endpoint: False,
    )

    assert decision == "repaired-liveness"
    assert ("repair", "nucleus-redis") in adapter.calls


def test_unreadable_probe_does_not_restart(
    store: Path, adapters: dict[str, _Adapter]
) -> None:
    """An unknown probe answer is not evidence, so nothing is repaired."""
    adapter = adapters["adapter"]
    adapter.live_answer = True

    decision = watchdog.test_instance(
        "redis",
        "nucleus-redis",
        is_configured=False,
        host_entry=_NATIVE,
        endpoint={"host": "127.0.0.1", "port": 6379, "protocol": "tcp"},
        probe=lambda endpoint: None,
    )

    assert decision == "live"
    assert ("repair", "nucleus-redis") not in adapter.calls


def test_looping_service_is_blocked_and_stopped(
    store: Path, adapters: dict[str, _Adapter], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Rule 3: a loop is broken, not restarted, and the block is recorded."""
    adapter = adapters["adapter"]
    adapter.live_answer = True
    monkeypatch.setattr(health_records, "is_looping", lambda instance: True)

    decision = watchdog.test_instance(
        "redis", "nucleus-redis", is_configured=False, host_entry=_NATIVE
    )

    assert decision == "looping"
    assert ("stop", "nucleus-redis") in adapter.calls
    assert health_records.field("redis", "class") == "crash-loop"


def test_generation_change_counts_one_restart(
    store: Path, adapters: dict[str, _Adapter]
) -> None:
    """A changed generation token is one restart, never a difference."""
    adapter = adapters["adapter"]
    adapter.live_answer = True
    health_records.initialize("redis")
    health_records.set_field("redis", "generation", 1)
    adapter.generation_answer = 500

    watchdog.test_instance(
        "redis", "nucleus-redis", is_configured=False, host_entry=_NATIVE
    )

    assert health_records.restart_count("redis") == 1


def test_first_observation_adopts_the_token(
    store: Path, adapters: dict[str, _Adapter]
) -> None:
    """A cold start records nothing, so it is never mistaken for a restart."""
    adapter = adapters["adapter"]
    adapter.live_answer = True

    watchdog.test_instance(
        "redis", "nucleus-redis", is_configured=False, host_entry=_NATIVE
    )

    assert health_records.field("redis", "generation") == 1
    assert health_records.restart_count("redis") == 0


def test_managed_services_skips_registry_blocks(
    store: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Registry-level keys, omitted entries, and socket-activated ones are excluded."""
    monkeypatch.setenv("NUCLEUS_HOST", "Windows")
    document = {
        "$schema": "x",
        "$logging": {},
        "omitted": {"hosts": {"Windows": {"type": "omitted"}}},
        "socketed": {
            "hosts": {"Windows": {"type": "windows-schtask", "socketActivated": True}}
        },
        "posix-only": {"hosts": {"NixOS": {"type": "nixos-systemctl"}}},
        "kept": {"hosts": {"Windows": {"type": "windows-native", "service": "x"}}},
    }

    kept = watchdog.managed_services(document)

    assert [key for key, _, _ in kept] == ["kept"]


def test_prefix_entry_expands_every_instance(store: Path) -> None:
    """A prefix-match entry contributes declared and live instances, deduplicated."""
    host_entry = {"type": "windows-schtask", "prefixMatch": True}

    targets = watchdog.instance_targets(
        "cloud-drives",
        host_entry,
        configured=("drive-b", "drive-a"),
        live=("drive-a", "drive-c"),
    )

    assert targets == (
        ("drive-a", "drive-a", True),
        ("drive-b", "drive-b", True),
        ("drive-c", "drive-c", False),
    )


def test_the_host_override_selects_the_registry_section(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The explicit host chooses which services section is managed."""
    monkeypatch.setenv("NUCLEUS_HOST", "NixOS")
    document = {
        "kept": {
            "hosts": {
                "NixOS": {"type": "nixos-systemctl", "service": "x"},
                "Windows": {"type": "windows-native", "service": "x"},
            }
        }
    }

    kept = watchdog.managed_services(document)

    assert [key for key, _, _ in kept] == ["kept"]
    assert kept[0][2]["type"] == "nixos-systemctl"


def test_a_padded_host_override_selects_the_registry_section(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Surrounding whitespace around the explicit host is ignored."""
    monkeypatch.setenv("NUCLEUS_HOST", " NixOS ")
    document = {
        "kept": {
            "hosts": {
                "NixOS": {"type": "nixos-systemctl", "service": "x"},
            }
        }
    }

    kept = watchdog.managed_services(document)

    assert [key for key, _, _ in kept] == ["kept"]


def test_an_unsupported_platform_without_an_override_is_an_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A platform with no registry host raises instead of reading another host."""
    monkeypatch.delenv("NUCLEUS_HOST", raising=False)
    monkeypatch.setattr(sys, "platform", "plan9")
    with pytest.raises(watchdog.WatchdogError, match="no registry host for platform"):
        watchdog._host()


def test_the_services_path_override_wins(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """NUCLEUS_SERVICES_JSON replaces the checkout registry path."""
    registry = tmp_path / "services.json"
    monkeypatch.setenv("NUCLEUS_SERVICES_JSON", str(registry))

    assert watchdog._services_path() == registry


def test_the_services_path_falls_back_to_the_checkout(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Without an override the registry sits under the repository root."""
    monkeypatch.delenv("NUCLEUS_SERVICES_JSON", raising=False)
    monkeypatch.setattr(watchdog.log_management, "repo_root", lambda: tmp_path)

    assert watchdog._services_path() == tmp_path / "src" / "modules" / "services.json"
