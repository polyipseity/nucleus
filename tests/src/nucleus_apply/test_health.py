"""Tests for the apply-time health checks."""

import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Self

import pytest

from nucleus.core import process, stream
from nucleus_apply import health
from nucleus_apply.console import ApplyError

"""Public API of this test module (empty)."""
__all__ = ()


def test_health_check_sops_decryption_is_hidden_secret(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Secret decryption never announces or prints its plaintext output."""
    plaintext = "decrypted-secret-plaintext"
    secrets = tmp_path / "src" / "secrets" / "users"
    secrets.mkdir(parents=True)
    secret = secrets / "self.yml"
    secret.write_text("encrypted", encoding="utf-8")
    monkeypatch.setattr(
        health.env, "machine_age_key_path", lambda root: tmp_path / "absent-key"
    )
    calls: list[tuple[tuple[str, ...], dict[str, object]]] = []

    def fake(argv: tuple[str, ...], **options: object) -> process.Completed:
        """Record the decryption options and answer with plaintext on both streams."""
        calls.append((argv, options))
        return process.Completed(
            argv=argv, returncode=0, stdout=plaintext, stderr=plaintext
        )

    monkeypatch.setattr(health.stream, "run", fake)
    health._check_secret_health(tmp_path)
    argv, options = calls[0]
    assert argv == ("sops", "-d", str(secret))
    assert options["display"] is stream.Display.HIDDEN
    assert options["reason"] is stream.HiddenReason.SECRET
    assert options["label"] == "health"
    assert options["check"] is False
    captured = capsys.readouterr()
    assert plaintext not in captured.out
    assert plaintext not in captured.err


def test_health_check_probes_stream_live_to_stderr(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Disk and connectivity probes stream live under the health label off stdout."""
    calls: list[dict[str, object]] = []

    def fake(argv: tuple[str, ...], **options: object) -> process.Completed:
        """Record the probe options and answer success."""
        calls.append(options)
        stdout = (
            "Filesystem 1024-blocks Used Available Capacity Mounted on\n"
            "/dev/disk 100 10 90 10% /\n"
            if argv[0] == "df"
            else ""
        )
        return process.Completed(argv=argv, returncode=0, stdout=stdout, stderr="")

    monkeypatch.setattr(health.stream, "run", fake)
    health._check_disk_space(Path("/tmp"), 1)
    health._check_connectivity()
    assert len(calls) == 3
    for options in calls:
        assert options["display"] is stream.Display.LIVE
        assert options["label"] == "health"
        assert options["check"] is False
        assert options["out"] is sys.stderr
        assert options["err"] is sys.stderr


def _stub_sudo(
    monkeypatch: pytest.MonkeyPatch, events: list[str], failure: str = ""
) -> None:
    """Replace the health sudo session with one recording its lifecycle."""

    class _Session:
        """A fake SudoSession recording start and stop."""

        def __init__(self, *, interactive: bool, interval: float = 55.0) -> None:
            """Keep the constructor contract without touching the host."""
            del interactive, interval

        @property
        def prefix(self) -> tuple[str, ...]:
            """Return the noninteractive prefix for the store audit."""
            return ("sudo", "-n")

        def start(self) -> Self:
            """Record the start or raise the configured authentication failure."""
            if failure:
                raise health.sudo.SudoAuthError(failure)
            events.append("start")
            return self

        def stop(self) -> None:
            """Record the session shutdown."""
            events.append("stop")

    monkeypatch.setattr(health.sudo, "SudoSession", _Session)


def _stub_checks(monkeypatch: pytest.MonkeyPatch) -> None:
    """Replace the non-store health checks so only the audit path runs."""
    monkeypatch.setattr(health, "_check_disk_space", lambda root, minimum: None)
    monkeypatch.setattr(health, "_check_connectivity", lambda: None)
    monkeypatch.setattr(health, "_check_secret_health", lambda root: None)


def _record_audit(
    monkeypatch: pytest.MonkeyPatch,
) -> list[tuple[Path, tuple[str, ...]]]:
    """Replace the store audit with one recording its root and prefix."""
    seen: list[tuple[Path, tuple[str, ...]]] = []

    def fake_audit(root: Path, *, sudo_prefix: Sequence[str]) -> None:
        """Record the audit root and the prefix it received."""
        seen.append((root, tuple(sudo_prefix)))

    monkeypatch.setattr(health, "audit", fake_audit)
    return seen


def test_health_store_audit_starts_and_stops_a_session_on_darwin(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A Darwin store audit runs inside one session and passes its prefix."""
    events: list[str] = []
    _stub_sudo(monkeypatch, events)
    _stub_checks(monkeypatch)
    seen = _record_audit(monkeypatch)
    monkeypatch.setattr(health.shutil, "which", lambda name: "/bin/nix")
    monkeypatch.setattr(health.platform, "system", lambda: "Darwin")
    health.run(Path("/repo"), min_free_bytes=0, secret_health=False, store_audit=True)
    assert seen == [(Path("/repo"), ("sudo", "-n"))]
    assert events == ["start", "stop"]


def test_health_store_audit_skips_the_session_on_non_darwin(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A non-Darwin store audit uses an empty prefix without constructing a session."""
    _stub_checks(monkeypatch)
    seen = _record_audit(monkeypatch)
    monkeypatch.setattr(health.shutil, "which", lambda name: "/bin/nix")
    monkeypatch.setattr(health.platform, "system", lambda: "Linux")
    monkeypatch.setattr(
        health.sudo,
        "SudoSession",
        lambda **options: pytest.fail("non-Darwin audit must not start a session"),
    )
    health.run(Path("/repo"), min_free_bytes=0, secret_health=False, store_audit=True)
    assert seen == [(Path("/repo"), ())]


def test_health_store_audit_skips_the_session_when_audit_will_not_run(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A Darwin run that cannot find nix neither audits nor starts a session."""
    _stub_checks(monkeypatch)
    seen = _record_audit(monkeypatch)
    monkeypatch.setattr(health.shutil, "which", lambda name: None)
    monkeypatch.setattr(health.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(
        health.sudo,
        "SudoSession",
        lambda **options: pytest.fail("a skipped audit must not start a session"),
    )
    health.run(Path("/repo"), min_free_bytes=0, secret_health=False, store_audit=True)
    assert seen == []


def test_health_store_audit_auth_failure_is_an_apply_error(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A failed session start reports the normal apply error and skips the audit."""
    events: list[str] = []
    _stub_sudo(monkeypatch, events, failure="sudo authentication failed with status 1")
    _stub_checks(monkeypatch)
    seen = _record_audit(monkeypatch)
    monkeypatch.setattr(health.shutil, "which", lambda name: "/bin/nix")
    monkeypatch.setattr(health.platform, "system", lambda: "Darwin")
    with pytest.raises(ApplyError) as raised:
        health.run(
            Path("/repo"), min_free_bytes=0, secret_health=False, store_audit=True
        )
    assert raised.value.code == 1
    assert raised.value.reported is True
    assert str(raised.value) == "sudo authentication failed with status 1"
    assert seen == []
    assert events == []
    assert (
        capsys.readouterr().err
        == "apply: error: sudo authentication failed with status 1\n"
    )
