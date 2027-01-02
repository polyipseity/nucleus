"""The watchdog's rule table, applied to scripted health records.

The rules and their order are shared policy across hosts, so these assert the
order rather than each rule in isolation: a block must win over a revival, and
a not-loaded record must not be started.
"""

import sys
import time
from collections.abc import Mapping
from pathlib import Path

import pytest

from nucleus.core import jsonio, stream
from nucleus_svc import health_records, watchdog

"""Public API of this test module."""
__all__: tuple[str, ...] = ()

"""A native service entry the adapter resolves."""
_NATIVE = {"type": "windows-native", "service": "nucleus-redis"}

"""The service entry of a daemon."""
_NATIVE_SERVICE = {"firing": "daemon"}

"""A timer host entry, which is probed but never started when idle."""
_TIMER = {
    "type": "windows-schtask",
    "taskPath": "\\nucleus\\sccache-gc",
}

"""The service entry of a timer job."""
_TIMER_SERVICE = {"firing": "timer"}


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
        self.start_error: Exception | None = None
        self.start_error_target: str = ""
        self.stop_error: Exception | None = None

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
        """Record a start, raising the scripted error for its target when one is set."""
        self.calls.append(("start", target))
        if self.start_error is not None and target == self.start_error_target:
            raise self.start_error

    def stop(self, target: str) -> None:
        """Record a stop, raising the scripted error when one is set."""
        self.calls.append(("stop", target))
        if self.stop_error is not None:
            raise self.stop_error

    def repair(self, target: str) -> None:
        """Record a repair, raising the scripted error when one is set."""
        self.calls.append(("repair", target))
        if isinstance(self.repair_error, Exception):
            raise self.repair_error


@pytest.fixture()
def store(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> health_records.HealthStore:
    """Return a USER-scope store with both scope roots redirected under ``tmp_path``."""
    monkeypatch.setattr(health_records.context, "user_root", lambda: tmp_path / "user")
    monkeypatch.setattr(
        health_records.context, "system_root", lambda: tmp_path / "system"
    )
    monkeypatch.setattr(health_records, "boot_id", lambda **_kwargs: "boot-1")
    return health_records.HealthStore(scope="user", root=tmp_path / "user")


@pytest.fixture()
def adapters(monkeypatch: pytest.MonkeyPatch) -> dict[str, _Adapter]:
    """Install one scripted adapter for every Windows service type."""
    adapter = _Adapter()
    monkeypatch.setattr(
        watchdog, "_ADAPTERS", {"windows-native": adapter, "windows-schtask": adapter}
    )
    return {"adapter": adapter}


def test_disabled_service_is_left_alone(
    store: health_records.HealthStore, adapters: dict[str, _Adapter]
) -> None:
    """Rule 1: a service the machine does not enable is not ours to start."""
    adapter = adapters["adapter"]
    adapter.enabled_answer = False

    decision = watchdog.test_instance(
        "redis",
        "nucleus-redis",
        store=store,
        is_configured=False,
        service=_NATIVE_SERVICE,
        host_entry=_NATIVE,
    )

    assert decision == "user-disabled"
    assert ("start", "nucleus-redis") not in adapter.calls


def test_blocked_record_beats_revival(
    store: health_records.HealthStore, adapters: dict[str, _Adapter]
) -> None:
    """Rule 2 before Rule 4: a blocked record is reported, never restarted."""
    adapter = adapters["adapter"]
    adapter.live_answer = False
    store.initialize("redis")
    store.set_blocked("redis", "crash-loop", "restart-loop")

    decision = watchdog.test_instance(
        "redis",
        "nucleus-redis",
        store=store,
        is_configured=False,
        service=_NATIVE_SERVICE,
        host_entry=_NATIVE,
    )

    assert decision == "blocked"
    assert ("start", "nucleus-redis") not in adapter.calls


def test_not_loaded_record_is_not_started(
    store: health_records.HealthStore, adapters: dict[str, _Adapter]
) -> None:
    """Rule 4b: only nucleus apply re-arms a not-loaded record."""
    adapter = adapters["adapter"]
    adapter.live_answer = False
    store.initialize("redis")
    store.set_field("redis", "state", "not-loaded")

    decision = watchdog.test_instance(
        "redis",
        "nucleus-redis",
        store=store,
        is_configured=False,
        service=_NATIVE_SERVICE,
        host_entry=_NATIVE,
    )

    assert decision == "not-loaded"
    assert ("start", "nucleus-redis") not in adapter.calls


def test_not_running_service_is_started(
    store: health_records.HealthStore, adapters: dict[str, _Adapter]
) -> None:
    """Rule 4: a live machine with a stopped service takes the one revival path."""
    adapter = adapters["adapter"]
    adapter.live_answer = False

    decision = watchdog.test_instance(
        "redis",
        "nucleus-redis",
        store=store,
        is_configured=False,
        service=_NATIVE_SERVICE,
        host_entry=_NATIVE,
    )

    assert decision == "started"
    assert ("start", "nucleus-redis") in adapter.calls


def test_a_failed_start_is_recorded_as_a_restart(
    store: health_records.HealthStore, adapters: dict[str, _Adapter]
) -> None:
    """A start the supervisor refuses is recorded, never raised out of the tick."""
    adapter = adapters["adapter"]
    adapter.live_answer = False
    adapter.start_error = watchdog.WatchdogError("start failed for nucleus-redis")
    adapter.start_error_target = "nucleus-redis"

    decision = watchdog.test_instance(
        "redis",
        "nucleus-redis",
        store=store,
        is_configured=False,
        service=_NATIVE_SERVICE,
        host_entry=_NATIVE,
    )

    restarts = store.field("redis", "restarts")
    assert decision == "start-failed"
    assert ("start", "nucleus-redis") in adapter.calls
    assert isinstance(restarts, list) and len(restarts) == 1


def test_a_failed_start_leaves_the_remaining_services_checked(
    store: health_records.HealthStore,
    adapters: dict[str, _Adapter],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """One refused start does not end the tick before the other services are read."""
    monkeypatch.setenv("NUCLEUS_HOST", "Windows")
    adapter = adapters["adapter"]
    adapter.start_error = watchdog.WatchdogError("start failed for nucleus-a")
    adapter.start_error_target = "nucleus-a"
    document = {
        "alpha": {
            "hosts": {
                "Windows": {
                    "type": "windows-native",
                    "service": "nucleus-a",
                    "scope": "user",
                }
            }
        },
        "beta": {
            "hosts": {
                "Windows": {
                    "type": "windows-native",
                    "service": "nucleus-b",
                    "scope": "user",
                }
            }
        },
    }

    decisions = watchdog.iteration(document)

    assert decisions == ("alpha:start-failed", "beta:started")
    assert ("start", "nucleus-a") in adapter.calls
    assert ("start", "nucleus-b") in adapter.calls


def test_run_keeps_ticking_after_a_failed_start(
    store: health_records.HealthStore,
    adapters: dict[str, _Adapter],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """The watchdog loop survives a refused start instead of exiting one."""
    monkeypatch.setenv("NUCLEUS_HOST", "Windows")
    adapter = adapters["adapter"]
    adapter.live_answer = False
    adapter.start_error = watchdog.WatchdogError("start failed for nucleus-redis")
    adapter.start_error_target = "nucleus-redis"
    registry = tmp_path / "services.json"
    registry.write_text(
        jsonio.dumps(
            {
                "redis": {
                    "hosts": {
                        "Windows": {
                            "type": "windows-native",
                            "service": "nucleus-redis",
                            "scope": "user",
                        }
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("NUCLEUS_SERVICES_JSON", str(registry))

    assert watchdog.run(oneshot=True) == 0


def test_idle_timer_is_probed_but_not_started(
    store: health_records.HealthStore, adapters: dict[str, _Adapter]
) -> None:
    """A timer job is never started by the watchdog when it is idle."""
    adapter = adapters["adapter"]
    adapter.live_answer = False

    decision = watchdog.test_instance(
        "sccache-gc",
        "\\nucleus\\sccache-gc",
        store=store,
        is_configured=True,
        service=_TIMER_SERVICE,
        host_entry=_TIMER,
    )

    assert decision == "timer-idle"
    assert ("start", "\\nucleus\\sccache-gc") not in adapter.calls


def test_a_timer_service_on_the_service_entry_is_not_started(
    store: health_records.HealthStore,
    adapters: dict[str, _Adapter],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The firing model lives on the service entry, so an idle timer is not started."""
    monkeypatch.setenv("NUCLEUS_HOST", "Windows")
    adapter = adapters["adapter"]
    adapter.live_answer = False
    document = {
        "sweep": {
            "displayName": "Sweep",
            "firing": "timer",
            "logging": {"capture": "none"},
            "hosts": {
                "Windows": {
                    "type": "windows-schtask",
                    "taskPath": "\\nucleus\\sweep",
                    "scope": "user",
                }
            },
        }
    }

    decisions = watchdog.iteration(document)

    assert decisions == ("sweep:timer-idle",)
    assert ("start", "\\nucleus\\sweep") not in adapter.calls


def test_ex_config_repairs_in_place(
    store: health_records.HealthStore, adapters: dict[str, _Adapter]
) -> None:
    """Rule 5: a broken configuration is repaired rather than restarted."""
    adapter = adapters["adapter"]
    adapter.live_answer = True
    adapter.last_exit_answer = watchdog.EX_CONFIG

    decision = watchdog.test_instance(
        "redis",
        "nucleus-redis",
        store=store,
        is_configured=False,
        service=_NATIVE_SERVICE,
        host_entry=_NATIVE,
    )

    assert decision == "repaired-config"
    assert ("repair", "nucleus-redis") in adapter.calls
    assert ("start", "nucleus-redis") not in adapter.calls


def test_failed_probe_repairs_in_place(
    store: health_records.HealthStore, adapters: dict[str, _Adapter]
) -> None:
    """Rule 6: a supervisor-live service failing its probe is wedged, so repair."""
    adapter = adapters["adapter"]
    adapter.live_answer = True

    decision = watchdog.test_instance(
        "redis",
        "nucleus-redis",
        store=store,
        is_configured=False,
        service=_NATIVE_SERVICE,
        host_entry=_NATIVE,
        endpoint={"host": "127.0.0.1", "port": 6379, "protocol": "tcp"},
        probe=lambda endpoint: False,
    )

    assert decision == "repaired-liveness"
    assert ("repair", "nucleus-redis") in adapter.calls


def test_unreadable_probe_does_not_restart(
    store: health_records.HealthStore, adapters: dict[str, _Adapter]
) -> None:
    """An unknown probe answer is not evidence, so nothing is repaired."""
    adapter = adapters["adapter"]
    adapter.live_answer = True

    decision = watchdog.test_instance(
        "redis",
        "nucleus-redis",
        store=store,
        is_configured=False,
        service=_NATIVE_SERVICE,
        host_entry=_NATIVE,
        endpoint={"host": "127.0.0.1", "port": 6379, "protocol": "tcp"},
        probe=lambda endpoint: None,
    )

    assert decision == "live"
    assert ("repair", "nucleus-redis") not in adapter.calls


def test_looping_service_is_blocked_and_stopped(
    store: health_records.HealthStore, adapters: dict[str, _Adapter]
) -> None:
    """Rule 3: a loop is broken, not restarted, and the block is recorded."""
    adapter = adapters["adapter"]
    adapter.live_answer = True
    store.initialize("redis")
    store.set_field("redis", "restarts", [int(time.time())] * 10)

    decision = watchdog.test_instance(
        "redis",
        "nucleus-redis",
        store=store,
        is_configured=False,
        service=_NATIVE_SERVICE,
        host_entry=_NATIVE,
    )

    assert decision == "looping"
    assert ("stop", "nucleus-redis") in adapter.calls
    assert store.field("redis", "class") == "crash-loop"


def test_a_failed_stop_after_a_looping_block_warns_and_keeps_the_tick(
    store: health_records.HealthStore,
    adapters: dict[str, _Adapter],
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A refused stop warns, keeps the block recorded, and never ends the tick."""
    adapter = adapters["adapter"]
    adapter.live_answer = True
    adapter.stop_error = watchdog.WatchdogError("stop refused")
    store.initialize("redis")
    store.set_field("redis", "restarts", [int(time.time())] * 10)

    decision = watchdog.test_instance(
        "redis",
        "nucleus-redis",
        store=store,
        is_configured=False,
        service=_NATIVE_SERVICE,
        host_entry=_NATIVE,
    )

    assert decision == "looping"
    assert store.field("redis", "class") == "crash-loop"
    assert "could not stop redis: stop refused" in capsys.readouterr().out


def test_generation_change_counts_one_restart(
    store: health_records.HealthStore, adapters: dict[str, _Adapter]
) -> None:
    """A changed generation token is one restart, never a difference."""
    adapter = adapters["adapter"]
    adapter.live_answer = True
    store.initialize("redis")
    store.set_field("redis", "generation", 1)
    adapter.generation_answer = 500

    watchdog.test_instance(
        "redis",
        "nucleus-redis",
        store=store,
        is_configured=False,
        service=_NATIVE_SERVICE,
        host_entry=_NATIVE,
    )

    assert store.restart_count("redis") == 1


def test_first_observation_adopts_the_token(
    store: health_records.HealthStore, adapters: dict[str, _Adapter]
) -> None:
    """A cold start records nothing, so it is never mistaken for a restart."""
    adapter = adapters["adapter"]
    adapter.live_answer = True

    watchdog.test_instance(
        "redis",
        "nucleus-redis",
        store=store,
        is_configured=False,
        service=_NATIVE_SERVICE,
        host_entry=_NATIVE,
    )

    assert store.field("redis", "generation") == 1
    assert store.restart_count("redis") == 0


def test_managed_services_skips_an_on_demand_entry(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An on-demand entry never reaches the watchdog for any scope filter."""
    monkeypatch.setenv("NUCLEUS_HOST", "MacBook")
    document = {
        "builder": {
            "hosts": {
                "MacBook": {
                    "type": "macos-launchctl",
                    "service": "org.nixos.linux-builder",
                    "scope": "system",
                    "onDemand": True,
                }
            }
        },
        "kept": {
            "hosts": {
                "MacBook": {
                    "type": "macos-launchctl",
                    "service": "local.kept",
                    "scope": "user",
                }
            }
        },
    }

    for scope in ("system", None):
        kept = watchdog.managed_services(document, scope=scope)

        assert "builder" not in [key for key, _, _ in kept], scope
    assert [key for key, _, _ in watchdog.managed_services(document, scope=None)] == [
        "kept"
    ]


def test_managed_services_skips_registry_blocks(
    store: health_records.HealthStore, monkeypatch: pytest.MonkeyPatch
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


def test_scope_filter_reads_each_declared_scope(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A scope filter keeps matching rows and refuses a row with no scope."""
    monkeypatch.setenv("NUCLEUS_HOST", "Windows")
    document = {
        "user-svc": {
            "hosts": {
                "Windows": {
                    "type": "windows-native",
                    "service": "user-svc",
                    "scope": "user",
                }
            }
        },
        "system-svc": {
            "hosts": {
                "Windows": {
                    "type": "windows-native",
                    "service": "system-svc",
                    "scope": "system",
                }
            }
        },
    }

    kept = watchdog.managed_services(document, scope="user")

    assert [key for key, _, _ in kept] == ["user-svc"]
    unscoped = {
        "unscoped": {
            "hosts": {"Windows": {"type": "windows-native", "service": "unscoped"}}
        }
    }
    with pytest.raises(watchdog.registry.console.SvcError, match="declares scope"):
        watchdog.managed_services(unscoped, scope="user")


def test_a_scope_filter_skips_an_omitted_entry_with_no_scope(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A host that omits a service declares no scope, and it never ends the tick."""
    monkeypatch.setenv("NUCLEUS_HOST", "MacBook")
    document = {
        "rdp": {"hosts": {"MacBook": {"type": "omitted", "platform": "macOS"}}},
        "kept": {
            "hosts": {
                "MacBook": {
                    "type": "macos-launchctl",
                    "service": "local.kept",
                    "scope": "user",
                }
            }
        },
    }

    for scope in ("user", "system", None):
        kept = watchdog.managed_services(document, scope=scope)

        assert [key for key, _, _ in kept] == (["kept"] if scope != "system" else []), (
            scope
        )


def test_prefix_entry_expands_every_instance(store: health_records.HealthStore) -> None:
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

    assert (
        watchdog._services_path() == tmp_path / "src" / "nucleus_svc" / "services.json"
    )


def test_a_posix_entry_skips_the_windows_instance_helpers(
    store: health_records.HealthStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A POSIX runtime entry reaches the rule table without a Windows probe."""
    monkeypatch.setenv("NUCLEUS_HOST", "NixOS")
    monkeypatch.setitem(watchdog._ADAPTERS, "nixos-systemctl", _Adapter())
    host_entry = {
        "type": "nixos-systemctl",
        "service": "demo-agent.service",
        "scope": "user",
    }
    document = {"demo-agent": {"hosts": {"NixOS": host_entry}}}
    windows_calls: list[str] = []

    def fail_configured(entry: Mapping[str, jsonio.JSON]) -> tuple[str, ...]:
        """Fail if a POSIX entry reaches the Windows configured helper."""
        windows_calls.append(f"configured:{entry.get('type')}")
        raise AssertionError("POSIX entry reached configured_instance_list")

    def fail_prefix(entry: Mapping[str, jsonio.JSON]) -> tuple[str, ...]:
        """Fail if a POSIX entry reaches the Windows live helper."""
        windows_calls.append(f"prefix:{entry.get('type')}")
        raise AssertionError("POSIX entry reached prefix_instance_list")

    monkeypatch.setattr(
        watchdog.service_instance, "configured_instance_list", fail_configured
    )
    monkeypatch.setattr(watchdog.service_instance, "prefix_instance_list", fail_prefix)
    seen: list[tuple[str, str, Mapping[str, jsonio.JSON], bool]] = []

    def spy(
        instance: str,
        target: str,
        *,
        is_configured: bool,
        host_entry: Mapping[str, jsonio.JSON],
        endpoint: Mapping[str, jsonio.JSON] | None = None,
        probe: object = None,
        **kwargs: object,
    ) -> str:
        """Record the call and report a live decision."""
        seen.append((instance, target, host_entry, is_configured))
        return "live"

    monkeypatch.setattr(watchdog, "test_instance", spy)

    decisions = watchdog.iteration(document)

    assert decisions == ("demo-agent:live",)
    assert seen == [("demo-agent", "demo-agent.service", host_entry, False)]
    assert windows_calls == []


def test_a_posix_prefix_entry_uses_posix_instance_resolution(
    store: health_records.HealthStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A POSIX prefix entry expands mounts and live units and binds each one."""
    monkeypatch.setenv("NUCLEUS_HOST", "MacBook")
    monkeypatch.setitem(watchdog._ADAPTERS, "macos-launchctl", _Adapter())
    host_entry = {
        "type": "macos-launchctl",
        "service": "local.cloud-mount.",
        "scope": "user",
        "launchdDomain": "gui",
        "prefixMatch": True,
        "logging": {"instanceDirs": {"user": ["cloud-drive-mount-<instance>"]}},
    }
    document = {"cloud-drive": {"hosts": {"MacBook": host_entry}}}
    mounts = ({"id": "iCloud", "enable": True, "remoteName": "iCloud"},)
    hosts_asked: list[str] = []

    def configured_mounts(host: str, **kwargs: object) -> tuple[jsonio.JSON, ...]:
        """Record the host the mounts are resolved for."""
        hosts_asked.append(host)
        return mounts

    live_entries: list[Mapping[str, jsonio.JSON]] = []

    def live_instances(
        entry: Mapping[str, jsonio.JSON], **kwargs: object
    ) -> tuple[str, ...]:
        """Record the entry queried for live instances and answer one unit."""
        live_entries.append(entry)
        return ("local.cloud-mount.live",)

    windows_calls: list[str] = []

    def fail_configured(entry: Mapping[str, jsonio.JSON]) -> tuple[str, ...]:
        """Fail if a POSIX prefix entry reaches the Windows configured helper."""
        windows_calls.append(f"configured:{entry.get('type')}")
        raise AssertionError("POSIX entry reached configured_instance_list")

    def fail_prefix(entry: Mapping[str, jsonio.JSON]) -> tuple[str, ...]:
        """Fail if a POSIX prefix entry reaches the Windows live helper."""
        windows_calls.append(f"prefix:{entry.get('type')}")
        raise AssertionError("POSIX entry reached prefix_instance_list")

    monkeypatch.setattr(watchdog.registry, "configured_mounts", configured_mounts)
    monkeypatch.setattr(watchdog.supervisor, "live_instances", live_instances)
    monkeypatch.setattr(
        watchdog.service_instance, "configured_instance_list", fail_configured
    )
    monkeypatch.setattr(watchdog.service_instance, "prefix_instance_list", fail_prefix)
    seen: list[tuple[str, str, Mapping[str, jsonio.JSON], bool]] = []

    def spy(
        instance: str,
        target: str,
        *,
        is_configured: bool,
        host_entry: Mapping[str, jsonio.JSON],
        endpoint: Mapping[str, jsonio.JSON] | None = None,
        probe: object = None,
        **kwargs: object,
    ) -> str:
        """Record the call and report a live decision."""
        seen.append((instance, target, host_entry, is_configured))
        return "live"

    monkeypatch.setattr(watchdog, "test_instance", spy)

    decisions = watchdog.iteration(document)

    assert decisions == (
        "local.cloud-mount.iCloud:live",
        "local.cloud-mount.live:live",
    )
    assert hosts_asked == ["MacBook"]
    assert live_entries == [host_entry]
    assert windows_calls == []
    assert [(target, is_configured) for _, target, _, is_configured in seen] == [
        ("local.cloud-mount.iCloud", True),
        ("local.cloud-mount.live", False),
    ]
    for instance, _, entry, _ in seen:
        assert entry["service"] == instance
        assert "prefixMatch" not in entry
        assert entry["type"] == "macos-launchctl"
        assert entry["logging"] == host_entry["logging"]


def test_a_windows_prefix_entry_still_uses_the_windows_helpers(
    store: health_records.HealthStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A Windows scheduled-task prefix keeps the Windows helpers and concrete entries."""
    monkeypatch.setenv("NUCLEUS_HOST", "Windows")
    monkeypatch.setitem(watchdog._ADAPTERS, "windows-schtask", _Adapter())
    host_entry = {
        "type": "windows-schtask",
        "taskPath": "\\NucleusCloudMount",
        "service": "NucleusCloudMount-",
        "scope": "user",
        "prefixMatch": True,
    }
    document = {"cloud-drive": {"hosts": {"Windows": host_entry}}}
    windows_calls: list[str] = []

    def configured_list(
        entry: Mapping[str, jsonio.JSON], **kwargs: object
    ) -> tuple[str, ...]:
        """Record the Windows configured lookup and answer one instance."""
        windows_calls.append("configured")
        return ("\\NucleusCloudMount\\NucleusCloudMount-One",)

    def prefix_list(
        entry: Mapping[str, jsonio.JSON], **kwargs: object
    ) -> tuple[str, ...]:
        """Record the Windows live lookup and answer one instance."""
        windows_calls.append("live")
        return ("\\NucleusCloudMount\\NucleusCloudMount-Live",)

    posix_calls: list[str] = []

    def configured_ids(
        entry: Mapping[str, jsonio.JSON], mounts: object, **kwargs: object
    ) -> tuple[str, ...]:
        """Record an unexpected POSIX configured lookup."""
        posix_calls.append("configured")
        return ()

    def live_instances(
        entry: Mapping[str, jsonio.JSON], **kwargs: object
    ) -> tuple[str, ...]:
        """Record an unexpected POSIX live lookup."""
        posix_calls.append("live")
        return ()

    monkeypatch.setattr(
        watchdog.service_instance, "configured_instance_list", configured_list
    )
    monkeypatch.setattr(watchdog.service_instance, "prefix_instance_list", prefix_list)
    monkeypatch.setattr(watchdog.entries, "configured_instance_ids", configured_ids)
    monkeypatch.setattr(watchdog.supervisor, "live_instances", live_instances)
    seen: list[tuple[str, str, Mapping[str, jsonio.JSON], bool]] = []

    def spy(
        instance: str,
        target: str,
        *,
        is_configured: bool,
        host_entry: Mapping[str, jsonio.JSON],
        endpoint: Mapping[str, jsonio.JSON] | None = None,
        probe: object = None,
        **kwargs: object,
    ) -> str:
        """Record the call and report a live decision."""
        seen.append((instance, target, host_entry, is_configured))
        return "live"

    monkeypatch.setattr(watchdog, "test_instance", spy)

    decisions = watchdog.iteration(document)

    assert decisions == (
        "\\NucleusCloudMount\\NucleusCloudMount-Live:live",
        "\\NucleusCloudMount\\NucleusCloudMount-One:live",
    )
    assert windows_calls == ["configured", "live"]
    assert posix_calls == []
    assert [(target, is_configured) for _, target, _, is_configured in seen] == [
        ("\\NucleusCloudMount\\NucleusCloudMount-Live", False),
        ("\\NucleusCloudMount\\NucleusCloudMount-One", True),
    ]
    for instance, _, entry, _ in seen:
        assert entry["taskPath"] == instance
        assert "prefixMatch" not in entry
        assert entry["service"] == "NucleusCloudMount-"
        assert entry["type"] == "windows-schtask"


def test_a_live_observation_records_generation_once(
    store: health_records.HealthStore,
    adapters: dict[str, _Adapter],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """One live observation writes the supervisor generation token exactly once."""
    adapter = adapters["adapter"]
    adapter.live_answer = True
    original = health_records.HealthStore.set_field
    generation_writes: list[jsonio.JSON] = []

    def recording_set_field(
        self: health_records.HealthStore,
        instance: str,
        name: str,
        value: jsonio.JSON,
        *,
        dry_run: bool = False,
        report: stream.Report | None = None,
        stage: str = "rebuild",
    ) -> None:
        """Record generation writes and delegate to the real setter."""
        if name == "generation":
            generation_writes.append(value)
        original(
            self, instance, name, value, dry_run=dry_run, report=report, stage=stage
        )

    monkeypatch.setattr(health_records.HealthStore, "set_field", recording_set_field)

    watchdog.test_instance(
        "redis",
        "nucleus-redis",
        store=store,
        is_configured=False,
        service=_NATIVE_SERVICE,
        host_entry=_NATIVE,
    )

    assert generation_writes == [1]


def test_watchdog_writes_user_and_system_entries_to_their_own_roots(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, adapters: dict[str, _Adapter]
) -> None:
    """Each entry's registry scope selects the root its record lands in."""
    monkeypatch.setenv("NUCLEUS_HOST", "MacBook")
    adapter = adapters["adapter"]
    adapter.live_answer = True
    monkeypatch.setitem(watchdog._ADAPTERS, "macos-launchctl", adapter)
    user_root = tmp_path / "user"
    system_root = tmp_path / "system"
    monkeypatch.setattr(health_records.context, "user_root", lambda: user_root)
    monkeypatch.setattr(health_records.context, "system_root", lambda: system_root)
    monkeypatch.setattr(health_records, "boot_id", lambda **_kwargs: "boot-1")
    document = {
        "user-svc": {
            "hosts": {
                "MacBook": {
                    "type": "macos-launchctl",
                    "service": "local.user-svc",
                    "scope": "user",
                }
            }
        },
        "system-svc": {
            "hosts": {
                "MacBook": {
                    "type": "macos-launchctl",
                    "service": "local.system-svc",
                    "scope": "system",
                }
            }
        },
    }

    decisions = watchdog.iteration(document)

    assert decisions == ("user-svc:live", "system-svc:live")
    user_store = health_records.HealthStore(scope="user", root=user_root)
    system_store = health_records.HealthStore(scope="system", root=system_root)
    assert user_store.field("user-svc", "generation") == 1
    assert system_store.field("system-svc", "generation") == 1
    assert not user_store.state_file("system-svc").exists()
    assert not system_store.state_file("user-svc").exists()


def test_windows_watchdog_writes_both_scopes_without_domain_filter(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, adapters: dict[str, _Adapter]
) -> None:
    """A Windows watchdog without a scope filter writes each record to its own root."""
    monkeypatch.setenv("NUCLEUS_HOST", "Windows")
    adapter = adapters["adapter"]
    adapter.live_answer = True
    user_root = tmp_path / "user"
    system_root = tmp_path / "system"
    monkeypatch.setattr(health_records.context, "user_root", lambda: user_root)
    monkeypatch.setattr(health_records.context, "system_root", lambda: system_root)
    monkeypatch.setattr(health_records, "boot_id", lambda **_kwargs: "boot-1")
    document = {
        "user-svc": {
            "hosts": {
                "Windows": {
                    "type": "windows-native",
                    "service": "user-svc",
                    "scope": "user",
                }
            }
        },
        "system-svc": {
            "hosts": {
                "Windows": {
                    "type": "windows-native",
                    "service": "system-svc",
                    "scope": "system",
                }
            }
        },
    }

    decisions = watchdog.iteration(document, scope=None)

    assert decisions == ("user-svc:live", "system-svc:live")
    user_store = health_records.HealthStore(scope="user", root=user_root)
    system_store = health_records.HealthStore(scope="system", root=system_root)
    assert user_store.field("user-svc", "generation") == 1
    assert system_store.field("system-svc", "generation") == 1
    assert not user_store.state_file("system-svc").exists()
    assert not system_store.state_file("user-svc").exists()
