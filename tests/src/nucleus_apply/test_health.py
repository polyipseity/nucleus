"""Tests for the apply-time health checks."""

import sys
from pathlib import Path

import pytest

from nucleus.core import process, stream
from nucleus_apply import health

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
