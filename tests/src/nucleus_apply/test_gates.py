"""Tests for the managed-service gate clearing and repair around a rebuild."""

import json
from collections.abc import Mapping
from pathlib import Path

import pytest

from nucleus.core import jsonio, process, stream, sudo
from nucleus.core.command import command_argv
from nucleus_apply import gates
from nucleus_apply.console import ApplyError

"""Public API of this test module (empty)."""
__all__ = ()


def _completed(status: int = 0, stdout: str = "") -> process.Completed:
    """Return a captured result with the given status and stdout."""
    return process.Completed(argv=(), returncode=status, stdout=stdout, stderr="")


def _capture_stream(
    monkeypatch: pytest.MonkeyPatch, *, stdout: str = ""
) -> list[dict[str, object]]:
    """Record each ``stream.run`` option set and answer ``stdout`` with success."""
    calls: list[dict[str, object]] = []

    def fake(argv: tuple[str, ...], **options: object) -> process.Completed:
        """Record the options and answer ``stdout``."""
        calls.append(options)
        return process.Completed(
            argv=tuple(argv), returncode=0, stdout=stdout, stderr=""
        )

    monkeypatch.setattr(gates.stream, "run", fake)
    return calls


def _assert_strict_env(options: Mapping[str, object]) -> None:
    """Assert the child carries the noninteractive environment marker."""
    env = options["env"]
    assert isinstance(env, Mapping)
    assert env[sudo.NONINTERACTIVE_ENV] == "1"


def _registry() -> dict[str, jsonio.JSON]:
    """Return a registry with one exact system entry and one prefix-match row."""
    return {
        "$schema": "./services.schema.json",
        "caddy": {
            "hosts": {
                "MacBook": {"type": "macos-launchctl", "service": "homebrew.mxcl.caddy"}
            }
        },
        "cloud-mount": {
            "hosts": {
                "MacBook": {
                    "type": "macos-launchctl",
                    "service": "cloud-mount@",
                    "prefixMatch": True,
                },
                "NixOS": {
                    "type": "nixos-systemctl",
                    "service": "cloud-mount@",
                    "prefixMatch": True,
                },
            }
        },
    }


def _write_registry(root: Path) -> None:
    """Write the fixture registry where the gate pass reads it."""
    target = root / "src" / "nucleus_svc" / "services.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(_registry()), encoding="utf-8")


def test_clear_enables_each_live_target(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every listed target is enabled once, prefix rows through their live instances."""
    _write_registry(tmp_path)
    monkeypatch.setattr(
        gates.registry_module.supervisor,
        "live_instances",
        lambda entry, **kwargs: (
            ("cloud-mount@home",) if entry.get("prefixMatch") is True else ()
        ),
    )
    enabled: list[tuple[str, ...]] = []

    def fake(argv: tuple[str, ...], **options: object) -> process.Completed:
        """Record the argv and answer success."""
        enabled.append(argv)
        return _completed()

    monkeypatch.setattr(gates.stream, "run", fake)
    assert gates.clear(tmp_path, "MacBook") == ("caddy", "cloud-mount@home")
    assert enabled == [
        command_argv(tmp_path / "src", "svc", "enable", "caddy"),
        command_argv(tmp_path / "src", "svc", "enable", "cloud-mount@home"),
    ]


def test_clear_skips_a_prefix_row_with_no_live_instance(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A configured-only prefix row names no unit, so there is no gate to clear."""
    _write_registry(tmp_path)
    monkeypatch.setattr(
        gates.registry_module.supervisor, "live_instances", lambda entry, **kwargs: ()
    )
    monkeypatch.setattr(gates.stream, "run", lambda *a, **k: _completed())
    assert gates.clear(tmp_path, "MacBook") == ("caddy",)


def test_clear_reports_a_failed_listing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A registry the gate pass cannot read is a hard error, not an empty pass."""
    monkeypatch.setattr(gates.stream, "run", lambda *a, **k: _completed())
    with pytest.raises(ApplyError):
        gates.clear(tmp_path, "MacBook")
    assert (
        "enable: error: could not list managed service targets for MacBook"
        in capsys.readouterr().err
    )


def test_clear_reports_a_failed_enable_pass(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A failing enable pass reports its hard error."""
    _write_registry(tmp_path)
    monkeypatch.setattr(
        gates.registry_module.supervisor, "live_instances", lambda entry, **kwargs: ()
    )
    monkeypatch.setattr(gates.stream, "run", lambda *a, **k: _completed(1))
    with pytest.raises(ApplyError):
        gates.clear(tmp_path, "MacBook")
    assert "enable: error: could not enable caddy" in capsys.readouterr().err


def test_entry_finds_an_exact_registry_row() -> None:
    """An exact key resolves to that service's host entry."""
    entry = gates._entry(_registry(), "MacBook", "caddy")
    assert entry is not None
    assert entry["service"] == "homebrew.mxcl.caddy"


def test_entry_falls_back_to_a_prefix_match_row() -> None:
    """An instance id resolves through its prefix-match row."""
    entry = gates._entry(_registry(), "NixOS", "cloud-mount@home")
    assert entry is not None
    assert entry["type"] == "nixos-systemctl"


def test_entry_refuses_a_target_no_row_names() -> None:
    """An unknown target resolves to nothing, which the caller reports."""
    assert gates._entry(_registry(), "MacBook", "nothing") is None


@pytest.mark.parametrize(
    ("scope", "domain", "expected"),
    (
        ("system", "gui", "system/label"),
        ("user", "gui", "gui/501/label"),
        ("user", "user", "user/501/label"),
        ("user", "agent", "agent/501/label"),
    ),
)
def test_target_resolution_matches_the_supervisor_helper(
    scope: str, domain: str, expected: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The launchd target carries the session uid only for per-user domains."""
    monkeypatch.setattr(gates, "_session_uid", lambda *a, **k: "501")
    assert gates._resolve_target(scope, domain, "label") == expected


@pytest.mark.parametrize(
    ("state", "enabled"),
    (
        ("enabled", True),
        ("static", True),
        ("disabled", False),
        ("masked", False),
        ("", False),
    ),
)
def test_systemd_enabled_is_install_information(
    state: str, enabled: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``is-enabled`` words decide whether the unit could have been installed."""
    monkeypatch.setattr(gates.stream, "run", lambda *a, **k: _completed(0, state))
    assert gates._systemd_enabled("unit", "--system") is enabled


def test_systemd_enabled_reads_a_switched_off_unit_despite_its_status(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A non-zero status with an answer is the switched-off unit, not a failed probe."""
    monkeypatch.setattr(gates.stream, "run", lambda *a, **k: _completed(1, "disabled"))
    assert gates._systemd_enabled("unit", "--system") is False
    assert capsys.readouterr().err == ""


def test_systemd_enabled_reports_a_probe_that_answered_nothing(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A failed probe with no answer is a hard error, never a disabled unit."""
    monkeypatch.setattr(gates.stream, "run", lambda *a, **k: _completed(1, ""))
    with pytest.raises(ApplyError):
        gates._systemd_enabled("unit", "--system")
    assert capsys.readouterr().err == (
        "enable: error: could not read the enabled state of unit\n"
    )


def test_session_uid_reports_a_probe_that_failed(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A uid probe that fails is a hard error rather than a target for uid 0."""
    monkeypatch.setattr(gates.stream, "run", lambda *a, **k: _completed(1, ""))
    with pytest.raises(ApplyError):
        gates._session_uid()
    assert capsys.readouterr().err == "enable: error: could not read the session uid\n"


def test_launchd_absence_is_a_failed_probe_not_a_crash(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Exit 113 means the job is not loaded, not that the probe broke."""
    monkeypatch.setattr(gates.shutil, "which", lambda name: "/bin/launchctl")
    monkeypatch.setattr(gates, "_session_uid", lambda *a, **k: "501")
    monkeypatch.setattr(gates.stream, "run", lambda *a, **k: _completed(113))
    entry = {"type": "macos-launchctl", "service": "label"}
    assert gates._launchd_loaded(entry, "label", "user", prefix=()) is False


def test_launchd_message_it_could_not_find_the_service(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A non-113 probe that says the service is missing is still an absence."""
    monkeypatch.setattr(gates.shutil, "which", lambda name: "/bin/launchctl")
    monkeypatch.setattr(gates, "_session_uid", lambda *a, **k: "501")
    monkeypatch.setattr(
        gates.stream,
        "run",
        lambda *a, **k: process.Completed(
            argv=(), returncode=2, stdout="", stderr="Could not find service"
        ),
    )
    entry = {"type": "macos-launchctl", "service": "label"}
    assert gates._launchd_loaded(entry, "label", "user", prefix=()) is False


def test_launchd_reports_an_unexpected_probe_failure(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A probe that fails for another reason is a hard error naming its status."""
    monkeypatch.setattr(gates.shutil, "which", lambda name: "/bin/launchctl")
    monkeypatch.setattr(gates, "_session_uid", lambda *a, **k: "501")
    monkeypatch.setattr(
        gates.stream,
        "run",
        lambda *a, **k: process.Completed(
            argv=(), returncode=7, stdout="", stderr="boom"
        ),
    )
    entry = {"type": "macos-launchctl", "service": "label"}
    with pytest.raises(ApplyError):
        gates._launchd_loaded(entry, "label", "user", prefix=())
    assert "launchctl exit 7" in capsys.readouterr().err


def test_launchd_system_probe_uses_noninteractive_sudo(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A system-scope launchd probe carries the noninteractive sudo prefix."""
    monkeypatch.setattr(gates.shutil, "which", lambda name: "/bin/launchctl")
    monkeypatch.setattr(gates, "_session_uid", lambda *a, **k: "501")
    seen: list[tuple[tuple[str, ...], dict[str, object]]] = []
    monkeypatch.setattr(
        gates.stream,
        "run",
        lambda argv, **options: seen.append((tuple(argv), options)) or _completed(0),
    )
    entry = {"type": "macos-launchctl", "service": "label"}
    assert (
        gates._launchd_loaded(entry, "label", "system", prefix=sudo.SUDO_PREFIX) is True
    )
    argv, options = seen[0]
    assert argv == (*sudo.SUDO_PREFIX, "launchctl", "print", "system/label")
    _assert_strict_env(options)


def test_repair_starts_only_the_unloaded_targets(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A loaded target is left alone; an unloaded one is started through the helper."""
    monkeypatch.setattr(gates, "_registry", lambda root: _registry())
    monkeypatch.setattr(
        gates,
        "_loaded",
        lambda entry, target, **k: target == "caddy",
    )
    started: list[tuple[str, ...]] = []
    monkeypatch.setattr(
        gates.stream,
        "run",
        lambda argv, **options: started.append(argv) or _completed(),
    )
    gates.repair(
        tmp_path,
        "MacBook",
        ("caddy", "cloud-mount@home", "cloud-mount@home"),
        prefix=sudo.SUDO_PREFIX,
    )
    assert started == [
        command_argv(tmp_path / "src", "svc", "start", "cloud-mount@home")
    ]


def test_repair_reports_an_unknown_target(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A target no row names is a hard error rather than a silent skip."""
    monkeypatch.setattr(gates, "_registry", lambda root: _registry())
    with pytest.raises(ApplyError):
        gates.repair(tmp_path, "MacBook", ("mystery",), prefix=sudo.SUDO_PREFIX)
    assert "enable: error: no registry entry for mystery" in capsys.readouterr().err


def test_repair_reports_a_failed_start(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A start that fails after the rebuild is a hard error naming the target."""
    monkeypatch.setattr(gates, "_registry", lambda root: _registry())
    monkeypatch.setattr(gates, "_loaded", lambda entry, target, **k: False)
    monkeypatch.setattr(gates.stream, "run", lambda argv, **options: _completed(1))
    with pytest.raises(ApplyError):
        gates.repair(tmp_path, "MacBook", ("caddy",), prefix=sudo.SUDO_PREFIX)
    assert capsys.readouterr().err == "enable: error: could not start caddy\n"


def test_gates_hide_enable_and_start_actions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Gate clear and repair archive their own summary under the enable label."""
    _write_registry(tmp_path)
    monkeypatch.setattr(
        gates.registry_module.supervisor, "live_instances", lambda entry, **kwargs: ()
    )
    calls: list[dict[str, object]] = []

    def fake(argv: tuple[str, ...], **options: object) -> process.Completed:
        """Record the action options and answer success."""
        del argv
        calls.append(options)
        return _completed()

    monkeypatch.setattr(gates.stream, "run", fake)
    gates.clear(tmp_path, "MacBook")
    assert calls[0]["display"] is stream.Display.HIDDEN
    assert calls[0]["reason"] is stream.HiddenReason.BACKGROUND
    assert calls[0]["label"] == "enable"
    assert calls[0]["check"] is False
    env = calls[0]["env"]
    assert isinstance(env, Mapping)
    assert env[sudo.NONINTERACTIVE_ENV] == "1"
    monkeypatch.setattr(gates, "_registry", lambda root: _registry())
    monkeypatch.setattr(gates, "_loaded", lambda entry, target, **k: False)
    calls.clear()
    gates.repair(tmp_path, "MacBook", ("caddy",), prefix=sudo.SUDO_PREFIX)
    assert calls[0]["display"] is stream.Display.HIDDEN
    assert calls[0]["reason"] is stream.HiddenReason.BACKGROUND
    assert calls[0]["label"] == "enable"
    assert calls[0]["check"] is False
    env = calls[0]["env"]
    assert isinstance(env, Mapping)
    assert env[sudo.NONINTERACTIVE_ENV] == "1"


def test_the_enable_pass_hides_every_enable_child(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every ``svc enable`` child of the pre-rebuild pass stays off the console."""
    _write_registry(tmp_path)
    monkeypatch.setattr(
        gates.registry_module.supervisor, "live_instances", lambda entry, **kwargs: ()
    )
    calls = _capture_stream(monkeypatch)

    gates.clear(tmp_path, "MacBook")

    assert calls
    assert all(call["display"] is stream.Display.HIDDEN for call in calls)


def test_gate_probe_keeps_its_dictionary_off_the_console(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A gate state probe is a machine-read answer, so neither sink is passed."""
    calls = _capture_stream(monkeypatch, stdout="state = running\n")

    gates._probe(("launchctl", "print", "system/local.example"))

    (call,) = calls
    assert call["display"] is stream.Display.HIDDEN
    assert call["reason"] is stream.HiddenReason.PROTOCOL
    assert call["label"] == "gate"
    assert call["check"] is False
    assert "out" not in call
    assert "err" not in call


def test_registry_reads_the_service_document(tmp_path: Path) -> None:
    """The registry comes from ``src/nucleus_svc/services.json`` and is an object."""
    target = tmp_path / "src" / "nucleus_svc" / "services.json"
    target.parent.mkdir(parents=True)
    target.write_text(json.dumps(_registry()), encoding="utf-8")
    assert "caddy" in gates._registry(tmp_path)


def test_registry_refuses_a_document_that_is_not_an_object(tmp_path: Path) -> None:
    """A registry that is not a JSON object is a hard error."""
    target = tmp_path / "src" / "nucleus_svc" / "services.json"
    target.parent.mkdir(parents=True)
    target.write_text("[]", encoding="utf-8")
    with pytest.raises(ApplyError):
        gates._registry(tmp_path)
