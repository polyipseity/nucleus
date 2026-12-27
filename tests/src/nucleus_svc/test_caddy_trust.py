"""Behaviour of ``caddy_trust``: the retry budget, the elevation, the recovery."""

import os

import pytest

from nucleus.core import stream
from nucleus_svc import caddy_trust

"""Public API of this test module (empty)."""
__all__ = ()


class _Completed:
    """A finished ``caddy trust``."""

    def __init__(self, ok: bool) -> None:
        """Record whether the command succeeded."""
        self.ok = ok


def _no_sleep(monkeypatch: pytest.MonkeyPatch) -> None:
    """Remove the retry delay, which is the only real time in this module."""
    monkeypatch.setattr(caddy_trust.time, "sleep", lambda _s: None)


def test_the_address_comes_from_the_service_registry(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    """The admin endpoint is declared, so it must not be hard-coded in the step."""
    services = tmp_path / "src" / "nucleus_svc" / "services.json"
    services.parent.mkdir(parents=True)
    services.write_text(
        '{"caddy": {"network": {"admin": {"host": "10.0.0.2", "port": 9999}}}}'
    )
    monkeypatch.setattr(caddy_trust.context, "repository_root", lambda: tmp_path)

    assert caddy_trust.admin_address() == "10.0.0.2:9999"


def test_the_admin_address_reads_the_registry_override(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    """The step follows NUCLEUS_SERVICES_JSON instead of the checkout path."""
    services = tmp_path / "custom" / "services.json"
    services.parent.mkdir()
    services.write_text(
        '{"caddy": {"network": {"admin": {"host": "10.0.0.9", "port": 1234}}}}'
    )
    monkeypatch.setenv("NUCLEUS_SERVICES_JSON", str(services))
    monkeypatch.setattr(
        caddy_trust.context,
        "repository_root",
        lambda: pytest.fail("the override must not read the checkout"),
    )

    assert caddy_trust.admin_address() == "10.0.0.9:1234"


def test_an_unreadable_registry_falls_back_to_the_loopback_endpoint(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    """GC and apply run before the registry exists on a fresh checkout."""
    monkeypatch.setattr(caddy_trust.context, "repository_root", lambda: tmp_path)

    assert caddy_trust.admin_address() == caddy_trust._FALLBACK


def test_the_sudo_path_elevates_with_the_live_path(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An elevated child without the caller's PATH cannot find caddy."""
    _no_sleep(monkeypatch)
    monkeypatch.setenv("PATH", "/custom/bin")
    seen: list[tuple[str, ...]] = []

    def run(argv: tuple[str, ...], **options: object) -> _Completed:
        """Record the invocation and succeed."""
        assert options["check"] is False
        assert options["display"] is stream.Display.LIVE
        assert options["label"] == "caddy-trust"
        seen.append(argv)
        return _Completed(True)

    monkeypatch.setattr(caddy_trust.stream, "run", run)

    assert caddy_trust.trust(
        "sudo",
        "127.0.0.1:2019",
        label="caddy-trust",
        sudo_prefix=("sudo", "-n"),
    )
    assert seen == [
        (
            "sudo",
            "-n",
            "env",
            f"PATH={os.environ['PATH']}",
            "caddy",
            "trust",
            "--address",
            "127.0.0.1:2019",
        )
    ]


def test_the_retry_budget_is_spent_before_reporting_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A proxy that never answers must not loop forever."""
    _no_sleep(monkeypatch)
    calls: list[str] = []

    def run(_argv: tuple[str, ...], **options: object) -> _Completed:
        """Fail every attempt."""
        assert options["check"] is False
        assert options["display"] is stream.Display.LIVE
        calls.append("try")
        return _Completed(False)

    monkeypatch.setattr(caddy_trust.stream, "run", run)

    assert not caddy_trust.trust(
        "user", "127.0.0.1:2019", label="caddy-trust", sudo_prefix=()
    )
    assert len(calls) == caddy_trust.ATTEMPTS


def test_a_sudo_run_recovers_the_proxy_then_retries(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The penalty-box proxy is the whole reason the launchd path exists."""
    _no_sleep(monkeypatch)
    monkeypatch.setattr(caddy_trust.shutil, "which", lambda _name: "/bin/caddy")
    monkeypatch.setattr(caddy_trust, "admin_address", lambda: "127.0.0.1:2019")
    attempts: list[str] = []

    def trust(
        mode: str,
        _address: str,
        *,
        label: str,
        sudo_prefix: object = (),
        **kwargs: object,
    ) -> bool:
        """Fail the first time, succeed once the proxy is back."""
        assert label == "caddy-trust"
        assert sudo_prefix == ("sudo", "-n")
        attempts.append(mode)
        return len(attempts) > 1

    prefixes: list[tuple[str, ...]] = []

    def recover(prefix: tuple[str, ...], **kwargs: object) -> bool:
        """Record the prefix handed to the launchd recovery path."""
        prefixes.append(prefix)
        return True

    monkeypatch.setattr(caddy_trust, "trust", trust)
    monkeypatch.setattr(caddy_trust, "_recover", recover)
    monkeypatch.setattr(caddy_trust, "SETTLE_SECONDS", 0)

    assert caddy_trust.run(("sudo",), sudo_prefix=("sudo", "-n")) == 0
    assert attempts == ["sudo", "sudo"]
    assert prefixes == [("sudo", "-n")]
    assert "after service recovery" in capsys.readouterr().out


def test_the_recovery_passes_the_session_prefix_to_supervisor_calls(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Bootout and bootstrap both receive the active noninteractive prefix."""
    seen: list[tuple[str, tuple[str, ...]]] = []
    monkeypatch.setattr(
        caddy_trust.supervisor,
        "bootout_wait",
        lambda target, prefix, **kwargs: (
            seen.append((f"bootout:{target}", prefix)) or True
        ),
    )
    monkeypatch.setattr(
        caddy_trust.supervisor,
        "bootstrap_plist",
        lambda scope, plist, target, prefix, **kwargs: (
            seen.append((f"bootstrap:{scope}:{plist}:{target}", prefix)) or (True, "")
        ),
    )
    assert caddy_trust._recover(("sudo", "-n")) is True
    assert seen == [
        (f"bootout:{caddy_trust.PROXY_TARGET}", ("sudo", "-n")),
        (
            f"bootstrap:system:{caddy_trust.PROXY_PLIST}:{caddy_trust.PROXY_TARGET}",
            ("sudo", "-n"),
        ),
    ]


def test_a_missing_caddy_is_a_notice_not_a_failure(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A host without the proxy installed should not report an error."""
    monkeypatch.setattr(caddy_trust.shutil, "which", lambda _name: None)

    assert caddy_trust.run(("user",), sudo_prefix=()) == 1
    assert "skipping local CA trust" in capsys.readouterr().out


def test_an_untrusted_user_ca_warns_and_does_not_fail_apply(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Trust is best effort; apply must still succeed."""
    monkeypatch.setattr(caddy_trust.shutil, "which", lambda _name: "/bin/caddy")
    monkeypatch.setattr(caddy_trust, "admin_address", lambda: "127.0.0.1:2019")
    monkeypatch.setattr(caddy_trust, "trust", lambda *a, **k: False)

    assert caddy_trust.run(("user",), sudo_prefix=()) == 2
    assert "continuing without failing apply" in capsys.readouterr().err
