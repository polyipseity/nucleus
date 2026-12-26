"""Tests for the four Windows posture steps."""

import pathlib

import pytest

from nucleus.core import process
from nucleus.core.output import Level
from nucleus_windows import system_posture

"""Public API of this module."""
__all__: tuple[str, ...] = ()


def _completed(
    argv: tuple[str, ...], returncode: int = 0, stdout: str = ""
) -> process.Completed:
    """Return a completed child with a fixed status."""
    return process.Completed(argv=argv, returncode=returncode, stdout=stdout, stderr="")


def _root(tmp_path: pathlib.Path) -> pathlib.Path:
    """Return a system root holding a powercfg the step can find."""
    executable = tmp_path / "System32" / "powercfg.exe"
    executable.parent.mkdir(parents=True, exist_ok=True)
    executable.write_text("")
    return tmp_path


def test_managed_keys_are_replaced(tmp_path: pathlib.Path) -> None:
    """A user's managed line is replaced, not appended to."""
    lines = ("Port 22", "PasswordAuthentication yes", "PermitRootLogin no")
    assert system_posture.managed_sshd_keys(lines, enabled=True) == (
        "Port 22",
        "PermitRootLogin no",
        *system_posture._SSHD_MANAGED,
    )


def test_a_commented_managed_key_is_replaced() -> None:
    """A commented-out managed key is owned too, so it does not survive."""
    assert system_posture.managed_sshd_keys(
        ("# PasswordAuthentication yes",), enabled=True
    ) == (*system_posture._SSHD_MANAGED,)


def test_disabling_removes_the_managed_keys() -> None:
    """Cleanup leaves only the lines this module does not own."""
    lines = ("Port 22", "KbdInteractiveAuthentication no")
    assert system_posture.managed_sshd_keys(lines, enabled=False) == ("Port 22",)


def test_missing_config_warns(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A machine without sshd_config is not a failure."""
    warned: list[str] = []
    monkeypatch.setattr(
        system_posture, "_emit", lambda m, level=None, **kwargs: warned.append(m)
    )
    assert system_posture.openssh_server(tmp_path) is False
    assert "OpenSSH server config not found at" in warned[0]


def test_enabling_writes_the_managed_lines(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Enabling rewrites the config and starts the service."""
    program_data = tmp_path
    config = program_data / "ssh" / "sshd_config"
    config.parent.mkdir()
    config.write_text("Port 22\nPasswordAuthentication yes\n")
    calls: list[tuple[str, ...]] = []
    monkeypatch.setattr(system_posture, "_service_known", lambda _n, **kwargs: True)
    monkeypatch.setattr(
        system_posture,
        "_service",
        lambda n, a, *rest, **kwargs: calls.append((n, a, *rest)),
    )
    assert system_posture.openssh_server(program_data, enabled=True) is True
    assert config.read_text().splitlines() == ["Port 22", *system_posture._SSHD_MANAGED]
    assert calls == [("sshd", "config", "start=auto"), ("sshd", "start")]


def test_disabling_stops_and_disables(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Cleanup stops the service, returns its startup type and closes the rule."""
    config = tmp_path / "ssh" / "sshd_config"
    config.parent.mkdir()
    config.write_text(f"{system_posture._SSHD_MANAGED[0]}\nPort 22\n")
    calls: list[object] = []
    monkeypatch.setattr(system_posture, "_service_known", lambda _n, **kwargs: True)
    monkeypatch.setattr(system_posture, "_service_running", lambda _n, **kwargs: True)
    monkeypatch.setattr(
        system_posture, "_service", lambda n, a, *r, **kwargs: calls.append((n, a, *r))
    )
    monkeypatch.setattr(
        system_posture,
        "_firewall",
        lambda n, *, enabled, **kwargs: calls.append((n, enabled)),
    )
    assert system_posture.openssh_server(tmp_path, enabled=False) is False
    assert config.read_text().splitlines() == ["Port 22"]
    assert calls == [
        ("sshd", "stop"),
        ("sshd", "config", "start=demand"),
        ("OpenSSH-Server-In-TCP", False),
    ]


def test_no_interfaces_warns(monkeypatch: pytest.MonkeyPatch) -> None:
    """A machine with no wireless interface is not a failure."""
    warned: list[str] = []
    monkeypatch.setattr(system_posture, "_registry_exists", lambda _p, **kwargs: False)
    monkeypatch.setattr(system_posture, "_registry_children", lambda _p, **kwargs: ())
    monkeypatch.setattr(
        system_posture, "_emit", lambda m, level=None, **kwargs: warned.append(m)
    )
    assert system_posture.wifi_mac_randomization(enabled=True) == ()
    assert warned == [
        "WlanSvc registry path not found; skipping Wi-Fi MAC randomization."
    ]


def test_only_wireless_adapters_are_written(monkeypatch: pytest.MonkeyPatch) -> None:
    """A Bluetooth entry is skipped and the wireless one is set."""
    written: list[tuple[str, str, int]] = []
    monkeypatch.setattr(system_posture, "_registry_exists", lambda _p, **kwargs: True)
    monkeypatch.setattr(
        system_posture, "_registry_children", lambda _p, **kwargs: ("{a}", "{b}")
    )
    monkeypatch.setattr(
        system_posture,
        "_registry_value",
        lambda path, name, **kwargs: (
            "Wi-Fi"
            if name == "InterfaceName" and path.endswith("{a}")
            else "Bluetooth Wireless"
            if name == "InterfaceDescription" and path.endswith("{b}")
            else None
        ),
    )
    monkeypatch.setattr(system_posture, "_registry_make", lambda _p, **kwargs: None)
    monkeypatch.setattr(
        system_posture,
        "_registry_set",
        lambda p, n, v, **kwargs: (written.append((p, n, v)), True)[1],
    )
    monkeypatch.setattr(system_posture, "_emit", lambda m, level=None, **kwargs: None)
    assert system_posture.wifi_mac_randomization(enabled=True) == ("Wi-Fi",)
    assert written == [
        (
            f"{system_posture._WLAN_INTERFACES}\\{{a}}\\Parameters",
            "RandomizationEnabled",
            1,
        )
    ]


def test_power_policy_applies_when_enabled(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Enabling runs every managed change against the resolved scheme."""
    scheme = "11111111-2222-3333-4444-555555555555"
    ran: list[tuple[str, ...]] = []

    def run(argv: tuple[str, ...], **_options: object) -> process.Completed:
        """Report the scheme for the query and record everything else."""
        if "/getactivescheme" in argv:
            return _completed(argv, stdout=f"Power Scheme GUID: {scheme}  (Balanced)")
        ran.append(argv[1:])
        return _completed(argv)

    monkeypatch.setattr(system_posture.stream, "run", run)
    system_posture.power_policy(_root(tmp_path), enabled=True)
    assert len(ran) == 9
    assert ran[0] == ("/change", "monitor-timeout-ac", "1")
    assert ran[2] == ("/setacvalueindex", scheme, "SUB_BUTTONS", "LIDACTION", "0")
    assert ran[-1] == ("/setactive", scheme)


def test_power_policy_restores_when_disabled(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Cleanup restores the documented Windows defaults."""
    scheme = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
    ran: list[tuple[str, ...]] = []

    def run(argv: tuple[str, ...], **_options: object) -> process.Completed:
        """Report the scheme for the query and record everything else."""
        if "/getactivescheme" in argv:
            return _completed(argv, stdout=f"GUID: {scheme}")
        ran.append(argv[1:])
        return _completed(argv)

    monkeypatch.setattr(system_posture.stream, "run", run)
    system_posture.power_policy(_root(tmp_path), enabled=False)
    assert ran[0] == ("/change", "monitor-timeout-ac", "10")
    assert ran[2] == ("/setacvalueindex", scheme, "SUB_BUTTONS", "LIDACTION", "1")


def test_a_missing_powercfg_is_an_error(tmp_path: pathlib.Path) -> None:
    """The step cannot converge without its executable."""
    with pytest.raises(FileNotFoundError, match="powercfg executable not found at"):
        system_posture.power_policy(tmp_path, enabled=True)


def test_an_unreadable_scheme_is_an_error(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A query that answers without a GUID is reported, not guessed."""
    monkeypatch.setattr(
        system_posture.stream,
        "run",
        lambda argv, **_o: _completed(tuple(argv), stdout="nothing useful"),
    )
    with pytest.raises(RuntimeError, match="Failed to parse active power scheme GUID"):
        system_posture.power_policy(_root(tmp_path), enabled=True)


def test_a_failing_powercfg_change_names_the_step(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A non-zero status reports the message that names the change."""
    scheme = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"

    def run(argv: tuple[str, ...], **_options: object) -> process.Completed:
        """Report the scheme for the query and fail every change."""
        if "/getactivescheme" in argv:
            return _completed(argv, stdout=f"GUID: {scheme}")
        return _completed(argv, 1)

    monkeypatch.setattr(system_posture.stream, "run", run)
    with pytest.raises(
        RuntimeError, match="Failed to set AC display timeout. Exit code: 1"
    ):
        system_posture.power_policy(_root(tmp_path), enabled=True)


def test_a_missing_caddy_warns(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Without the binary there is nothing to trust."""
    warned: list[str] = []
    monkeypatch.setattr(system_posture.shutil, "which", lambda _n: None)
    monkeypatch.setattr(
        system_posture, "_emit", lambda m, level=None, **kwargs: warned.append(m)
    )
    assert system_posture.trust_caddy_local_ca(tmp_path, enabled=True) is False
    assert warned == [
        "caddy binary not found in PATH; skipping local CA trust convergence."
    ]


def test_caddy_trusts_the_declared_admin_endpoint(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The endpoint comes from services.json, not a guess."""
    services = tmp_path / "src" / "nucleus_svc" / "services.json"
    services.parent.mkdir(parents=True)
    services.write_text(
        '{"caddy": {"network": {"admin": {"host": "10.0.0.1", "port": 2020}}}}'
    )
    launched: list[tuple[str, ...]] = []
    monkeypatch.setattr(system_posture.shutil, "which", lambda _n: "/bin/caddy")
    monkeypatch.setattr(
        system_posture.stream,
        "run",
        lambda argv, **_o: (launched.append(tuple(argv)), _completed(tuple(argv)))[1],
    )
    assert system_posture.trust_caddy_local_ca(tmp_path, enabled=True) is True
    assert launched == [("/bin/caddy", "trust", "--address", "10.0.0.1:2020")]


def test_caddy_exhausting_the_retries_warns(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Trust that never converges is a warning, never a rollback."""
    warned: list[str] = []
    monkeypatch.setattr(system_posture.shutil, "which", lambda _n: "/bin/caddy")
    monkeypatch.setattr(system_posture.time, "sleep", lambda _s: None)
    monkeypatch.setattr(
        system_posture,
        "_emit",
        lambda m, level=None, **kwargs: (
            warned.append(m) if level is Level.WARNING else None
        ),
    )
    monkeypatch.setattr(
        system_posture.stream,
        "run",
        lambda argv, **_o: _completed(tuple(argv), 1),
    )
    assert (
        system_posture.trust_caddy_local_ca(tmp_path, enabled=True, attempts=2) is False
    )
    assert warned == [
        f"failed to trust local CA from {system_posture._DEFAULT_ADMIN} after 2 attempts"
    ]


def test_caddy_disabled_does_nothing(tmp_path: pathlib.Path) -> None:
    """A disabled feature attempts no trust."""
    assert system_posture.trust_caddy_local_ca(tmp_path, enabled=False) is False


def test_a_missing_repo_root_is_an_error(tmp_path: pathlib.Path) -> None:
    """The step names the root it could not find."""
    with pytest.raises(FileNotFoundError, match="RepoRoot does not exist"):
        system_posture.trust_caddy_local_ca(tmp_path / "absent", enabled=True)
