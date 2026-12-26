"""Tests for the apply-time health checks."""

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
    assert "health: secret health ok\n" in captured.out


def test_zero_min_free_disables_only_the_disk_check(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A zero floor emits the explicit notice and still runs the other checks."""
    seen: list[str] = []
    monkeypatch.setattr(
        health, "_check_connectivity", lambda **kwargs: seen.append("network")
    )
    monkeypatch.setattr(
        health, "_check_secret_health", lambda root, **kwargs: seen.append("secrets")
    )
    health.run(Path("/repo"), min_free_bytes=0, secret_health=True)
    assert seen == ["network", "secrets"]
    assert (
        "health: disk space check disabled (--min-free-bytes 0)\n"
        in capsys.readouterr().out
    )


def test_disk_check_uses_the_filesystem_holding_the_nix_store(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """An existing Nix store path supplies the filesystem for ``disk_usage``."""
    store = tmp_path / "store"
    store.mkdir()
    root = tmp_path / "repo"
    (root / "src").mkdir(parents=True)
    monkeypatch.setattr(health.env, "nix_store_path", lambda: store)
    seen: list[Path] = []

    class _Usage:
        """A fake disk-usage answer carrying only the free byte count."""

        free = 20_000_000_000

    def fake_usage(path: Path) -> _Usage:
        """Record the filesystem path and answer a sufficient free-space value."""
        seen.append(path)
        return _Usage()

    monkeypatch.setattr(health.shutil, "disk_usage", fake_usage)
    health._check_disk_space(root, 16000000000)
    assert seen == [store]
    out = capsys.readouterr().out
    assert str(store) in out
    assert "GiB" in out and "MiB" in out


def test_disk_check_falls_back_to_repo_src_when_store_does_not_exist(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A missing store path falls back to the repository src path explicitly."""
    root = tmp_path / "repo"
    (root / "src").mkdir(parents=True)
    monkeypatch.setattr(health.env, "nix_store_path", lambda: tmp_path / "absent")
    seen: list[Path] = []

    class _Usage:
        """A fake disk-usage answer carrying only the free byte count."""

        free = 20_000_000_000

    monkeypatch.setattr(
        health.shutil,
        "disk_usage",
        lambda path: seen.append(path) or _Usage(),
    )
    health._check_disk_space(root, 1)
    assert seen == [root / "src"]


def test_disk_check_reports_mib_gib_and_path_when_below_floor(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """An insufficient floor names the selected path with MiB and GiB text."""
    store = tmp_path / "store"
    store.mkdir()
    monkeypatch.setattr(health.env, "nix_store_path", lambda: store)

    class _Usage:
        """A fake disk-usage answer below the floor."""

        free = 1_500_000_000

    monkeypatch.setattr(health.shutil, "disk_usage", lambda path: _Usage())
    with pytest.raises(ApplyError):
        health._check_disk_space(tmp_path, 16000000000)
    err = capsys.readouterr().err
    assert "health: error:" in err
    assert str(store) in err
    assert "MiB" in err and "GiB" in err


def test_disk_check_names_the_path_when_it_cannot_be_statted(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A stat failure is an F1 error naming the selected path, never a silent pass."""
    store = tmp_path / "store"
    store.mkdir()
    root = tmp_path / "repo"
    monkeypatch.setattr(health.env, "nix_store_path", lambda: store)

    def fail(path: Path) -> object:
        """Raise the operating-system error for the selected path."""
        raise OSError(f"cannot stat {path}")

    monkeypatch.setattr(health.shutil, "disk_usage", fail)
    with pytest.raises(ApplyError):
        health._check_disk_space(root, 1)
    err = capsys.readouterr().err
    assert "health: error:" in err
    assert str(store) in err


def test_health_connectivity_probes_are_hidden_background_and_report_one_line(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Each connectivity probe suppresses curl headers and prints one status line."""
    calls: list[tuple[tuple[str, ...], dict[str, object]]] = []

    def fake(argv: tuple[str, ...], **options: object) -> process.Completed:
        """Record the hidden probe and answer HTTP 200."""
        calls.append((argv, options))
        return process.Completed(argv=argv, returncode=0, stdout="200", stderr="")

    monkeypatch.setattr(health.stream, "run", fake)
    health._check_connectivity()
    assert len(calls) == len(health._CONNECTIVITY_TARGETS)
    for (argv, options), target in zip(
        calls, health._CONNECTIVITY_TARGETS, strict=True
    ):
        assert argv == (
            "curl",
            "-fsSI",
            "--max-time",
            "10",
            "-o",
            "/dev/null",
            "-w",
            "%{http_code}",
            target,
        )
        assert options["display"] is stream.Display.HIDDEN
        assert options["reason"] is stream.HiddenReason.BACKGROUND
        assert options["label"] == "health"
        assert options["check"] is False
    out = capsys.readouterr().out
    for target in health._CONNECTIVITY_TARGETS:
        assert f"health: {target}: HTTP 200\n" in out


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

        def start(self, **kwargs: object) -> Self:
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
    monkeypatch.setattr(health, "_check_connectivity", lambda **kwargs: None)
    monkeypatch.setattr(health, "_check_secret_health", lambda root, **kwargs: None)


def _record_audit(
    monkeypatch: pytest.MonkeyPatch,
) -> list[tuple[Path, tuple[str, ...]]]:
    """Replace the store audit with one recording its root and prefix."""
    seen: list[tuple[Path, tuple[str, ...]]] = []

    def fake_audit(root: Path, *, sudo_prefix: Sequence[str], **kwargs: object) -> None:
        """Record the audit root and the prefix it received."""
        seen.append((root, tuple(sudo_prefix)))

    monkeypatch.setattr(health, "audit", fake_audit)
    return seen


def test_health_explicit_sudo_prefix_is_forwarded_without_a_session(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An explicit prefix forwards to the audit and never constructs SudoSession."""
    _stub_checks(monkeypatch)
    seen = _record_audit(monkeypatch)
    monkeypatch.setattr(health.shutil, "which", lambda name: "/bin/nix")
    monkeypatch.setattr(health.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(
        health.sudo,
        "SudoSession",
        lambda **options: pytest.fail("explicit prefix must not start a session"),
    )
    health.run(
        Path("/repo"),
        min_free_bytes=0,
        secret_health=False,
        store_audit=True,
        sudo_prefix=("sudo", "-n"),
    )
    assert seen == [(Path("/repo"), ("sudo", "-n"))]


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
    _stub_sudo(
        monkeypatch,
        events,
        failure="sudo -v failed with status 1: a password is required",
    )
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
    assert str(raised.value) == "sudo -v failed with status 1: a password is required"
    assert seen == []
    assert events == []
    assert (
        capsys.readouterr().err
        == "apply: error: sudo -v failed with status 1: a password is required\n"
    )
