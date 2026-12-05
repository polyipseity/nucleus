"""Tests for log rotation, expiry, and the SYSTEM log escalation."""

from pathlib import Path

import pytest

from nucleus_gc import console, context, logs, options

"""Public API of this test module (empty)."""
__all__ = ()

"""The schema the logging defaults are read from."""
SCHEMA = """{
  "definitions": {
    "loggingEntry": {
      "properties": {
        "compress": {"default": true},
        "maxFiles": {"default": 4},
        "maxSize": {"default": 10000000}
      }
    }
  }
}
"""


@pytest.fixture
def checkout(repo: Path) -> Path:
    """Add the logging schema beside the service registry."""
    (repo / "src" / "modules" / "services.schema.json").write_text(SCHEMA)
    return repo


@pytest.fixture
def calls(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, ...]]:
    """Record every logs child and answer with status zero."""
    recorded: list[tuple[str, ...]] = []

    def forward(argv: tuple[str, ...], **_options: object) -> int:
        """Stand in for the real child and record the call."""
        recorded.append(tuple(argv))
        return 0

    monkeypatch.setattr(logs.runner, "forward", forward)
    return recorded


def test_missing_registry_skips_the_step(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A checkout without the registry says so instead of guessing a path."""
    assert logs.rotate_and_expire(tmp_path, options.Options()) == 0
    assert (
        capsys.readouterr().out
        == "gc: services.json not found; skipping log rotation\n"
    )


def test_user_scope_rotates_and_expires(
    checkout: Path, calls: list[tuple[str, ...]], monkeypatch: pytest.MonkeyPatch
) -> None:
    """With one log root only the user scope runs, with the schema defaults."""
    monkeypatch.setenv("NUCLEUS_LOG_DIR", str(checkout / "logs"))
    monkeypatch.setenv("NUCLEUS_SYSTEM_LOG_DIR", str(checkout / "logs"))
    monkeypatch.setenv("NUCLEUS_LOGS_BIN", "/stub/logs")
    assert logs.rotate_and_expire(checkout, options.Options()) == 0
    assert calls == [
        (
            "/stub/logs",
            "rotate",
            "--scope",
            "user",
            "--max-size",
            "10000000",
            "--max-files",
            "4",
            "--compress",
            "true",
        ),
        ("/stub/logs", "expire", "--scope", "user", "--expiry", "7d"),
    ]


def test_flags_override_the_schema_defaults(
    checkout: Path, calls: list[tuple[str, ...]], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Explicit flags and the log expiry variable reach the child."""
    monkeypatch.setenv("NUCLEUS_LOG_DIR", str(checkout / "logs"))
    monkeypatch.setenv("NUCLEUS_SYSTEM_LOG_DIR", str(checkout / "logs"))
    monkeypatch.setenv("NUCLEUS_LOGS_BIN", "/stub/logs")
    monkeypatch.setenv("NUCLEUS_LOG_EXPIRY", "3d")
    flags = options.parse(
        ("--log-max-size", "2048", "--log-max-files", "9", "--log-compress", "false")
    )
    assert logs.rotate_and_expire(checkout, flags) == 0
    assert calls[0][-6:] == (
        "--max-size",
        "2048",
        "--max-files",
        "9",
        "--compress",
        "false",
    )
    assert calls[1] == ("/stub/logs", "expire", "--scope", "user", "--expiry", "3d")


def test_system_scope_runs_when_writable(
    checkout: Path, calls: list[tuple[str, ...]], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A writable SYSTEM root rotates in place, without escalation."""
    monkeypatch.setenv("NUCLEUS_LOG_DIR", str(checkout / "user-logs"))
    monkeypatch.setenv("NUCLEUS_SYSTEM_LOG_DIR", str(checkout / "system-logs"))
    monkeypatch.setenv("NUCLEUS_LOGS_BIN", "/stub/logs")
    monkeypatch.setattr(logs.os, "access", lambda _path, _mode: True)
    assert logs.rotate_and_expire(checkout, options.Options()) == 0
    assert [call[1] for call in calls] == ["rotate", "expire", "rotate", "expire"]
    assert calls[2][3] == "system"


def test_unwritable_system_scope_escalates(
    checkout: Path,
    calls: list[tuple[str, ...]],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """An unwritable SYSTEM root is rotated by the helper under sudo."""
    monkeypatch.setenv("NUCLEUS_LOG_DIR", str(checkout / "user-logs"))
    monkeypatch.setenv("NUCLEUS_SYSTEM_LOG_DIR", str(checkout / "system-logs"))
    monkeypatch.setenv("NUCLEUS_LOGS_BIN", "/stub/logs")
    monkeypatch.setattr(logs.os, "access", lambda _path, _mode: False)
    monkeypatch.setattr(logs.shutil, "which", lambda _name: "/usr/bin/sudo")
    monkeypatch.setattr(context, "is_root", lambda: False)
    assert logs.rotate_and_expire(checkout, options.Options()) == 0
    assert "escalating to root" in capsys.readouterr().out
    escalated = calls[-1]
    assert escalated[:4] == (
        "sudo",
        "env",
        f"NUCLEUS_REPO_ROOT={checkout}",
        "NUCLEUS_LOG_EXPIRY=7d",
    )
    assert escalated[-2:] == (
        str(checkout / "src" / "scripts" / "services" / "log-gc.sh"),
        "system",
    )


def test_unwritable_system_scope_without_sudo_warns(
    checkout: Path,
    calls: list[tuple[str, ...]],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Without an escalation path the SYSTEM scope is skipped with a warning."""
    monkeypatch.setenv("NUCLEUS_LOG_DIR", str(checkout / "user-logs"))
    monkeypatch.setenv("NUCLEUS_SYSTEM_LOG_DIR", str(checkout / "system-logs"))
    monkeypatch.setenv("NUCLEUS_LOGS_BIN", "/stub/logs")
    monkeypatch.setattr(logs.os, "access", lambda _path, _mode: False)
    monkeypatch.setattr(logs.shutil, "which", lambda _name: None)
    assert logs.rotate_and_expire(checkout, options.Options()) == 0
    assert "cannot escalate; skipping" in capsys.readouterr().err
    assert len(calls) == 2


def test_last_failure_is_returned(
    checkout: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The step reports the last failing child, as the shell's accumulator did."""
    monkeypatch.setenv("NUCLEUS_LOG_DIR", str(checkout / "logs"))
    monkeypatch.setenv("NUCLEUS_SYSTEM_LOG_DIR", str(checkout / "logs"))
    monkeypatch.setenv("NUCLEUS_LOGS_BIN", "/stub/logs")
    statuses = iter((2, 3))

    def forward(argv: tuple[str, ...], **_options: object) -> int:
        """Stand in for the real child and record the call."""
        return next(statuses)

    monkeypatch.setattr(logs.runner, "forward", forward)
    assert logs.rotate_and_expire(checkout, options.Options()) == 3


def test_missing_schema_default_is_an_error(
    checkout: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A registry without a readable default is a hard error, not an empty value."""
    (checkout / "src" / "modules" / "services.schema.json").write_text("{}")
    monkeypatch.setenv("NUCLEUS_LOG_DIR", str(checkout / "logs"))
    with pytest.raises(console.GcError):
        logs.rotate_and_expire(checkout, options.Options())
