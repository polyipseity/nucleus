"""Tests for log rotation, expiry, and the SYSTEM log escalation."""

from pathlib import Path

import pytest

from nucleus.core import logs_settings, process, sudo
from nucleus.core.command import command_argv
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
    (repo / "src" / "nucleus_svc" / "services.schema.json").write_text(SCHEMA)
    return repo


@pytest.fixture
def calls(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, ...]]:
    """Record every logs child and answer with status zero."""
    recorded: list[tuple[str, ...]] = []

    def run(argv: tuple[str, ...], **_options: object) -> process.Completed:
        """Stand in for the real child and record the call."""
        recorded.append(tuple(argv))
        return process.Completed(argv=tuple(argv), returncode=0, stdout="", stderr="")

    monkeypatch.setattr(logs.stream, "run", run)
    return recorded


def test_the_size_fallback_is_the_rotation_constant() -> None:
    """The gc size fallback is the rotation constant both commands share."""
    assert logs._FALLBACKS["maxSize"] == str(logs_settings.ROTATION_MAX_SIZE)


def test_the_defaults_are_read_strictly_through_the_shared_reader(
    checkout: Path, calls: list[tuple[str, ...]], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every logging default comes from the shared reader, read strictly under ``gc``."""
    seen: list[tuple[Path, str, str, str, bool]] = []

    def reader(
        root: Path,
        field: str,
        fallback: str,
        command: str,
        *,
        strict: bool = False,
    ) -> str:
        """Record the read and answer the fallback the caller handed over."""
        seen.append((root, field, fallback, command, strict))
        return fallback

    monkeypatch.setattr(logs_settings, "logging_default", reader)
    monkeypatch.setenv("NUCLEUS_LOG_DIR", str(checkout / "logs"))
    monkeypatch.setenv("NUCLEUS_SYSTEM_LOG_DIR", str(checkout / "logs"))
    assert logs.rotate_and_expire(checkout, options.Options(), sudo_prefix=()) == 0
    assert seen == [
        (checkout, "maxSize", str(logs_settings.ROTATION_MAX_SIZE), "gc", True),
        (checkout, "maxFiles", "4", "gc", True),
        (checkout, "compress", "true", "gc", True),
    ]
    # WHY the recorded children: the fixture stands in for both commands, so the
    # result never depends on a real child the host may not run.
    assert len(calls) == 2


def test_missing_registry_reports_a_no_op(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A checkout without the registry reports a no-op instead of guessing a path."""
    assert logs.rotate_and_expire(tmp_path, options.Options(), sudo_prefix=()) == 0
    out = capsys.readouterr().out
    assert out == "GC: services.json not found, log rotation is a no-op\n"
    assert "skipping" not in out


def test_unwritable_system_scope_as_root_reports_a_no_op(
    checkout: Path,
    calls: list[tuple[str, ...]],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Root without sudo leaves unwritable SYSTEM logs alone as a no-op."""
    monkeypatch.setenv("NUCLEUS_LOG_DIR", str(checkout / "user-logs"))
    monkeypatch.setenv("NUCLEUS_SYSTEM_LOG_DIR", str(checkout / "system-logs"))
    monkeypatch.setattr(logs.os, "access", lambda _path, _mode: False)
    monkeypatch.setattr(context, "is_root", lambda: True)
    assert logs.rotate_and_expire(checkout, options.Options(), sudo_prefix=()) == 0
    captured = capsys.readouterr()
    assert (
        f"system log dir '{checkout / 'system-logs'}' is not writable and sudo is "
        "unavailable, system log rotation is a no-op"
    ) in captured.err
    assert "skipping" not in captured.out + captured.err


def test_user_scope_rotates_and_expires(
    checkout: Path, calls: list[tuple[str, ...]], monkeypatch: pytest.MonkeyPatch
) -> None:
    """With one log root only the user scope runs, with the schema defaults."""
    monkeypatch.setenv("NUCLEUS_LOG_DIR", str(checkout / "logs"))
    monkeypatch.setenv("NUCLEUS_SYSTEM_LOG_DIR", str(checkout / "logs"))
    assert logs.rotate_and_expire(checkout, options.Options(), sudo_prefix=()) == 0
    assert calls == [
        command_argv(
            checkout / "src",
            "logs",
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
        command_argv(
            checkout / "src", "logs", "expire", "--scope", "user", "--expiry", "7d"
        ),
    ]


def test_flags_override_the_schema_defaults(
    checkout: Path, calls: list[tuple[str, ...]], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Explicit flags and the log expiry variable reach the child."""
    monkeypatch.setenv("NUCLEUS_LOG_DIR", str(checkout / "logs"))
    monkeypatch.setenv("NUCLEUS_SYSTEM_LOG_DIR", str(checkout / "logs"))
    monkeypatch.setenv("NUCLEUS_LOG_EXPIRY", "3d")
    flags = options.parse(
        ("--log-max-size", "2048", "--log-max-files", "9", "--log-compress", "false")
    )
    assert logs.rotate_and_expire(checkout, flags, sudo_prefix=()) == 0
    assert calls[0][-6:] == (
        "--max-size",
        "2048",
        "--max-files",
        "9",
        "--compress",
        "false",
    )
    assert calls[1] == command_argv(
        checkout / "src", "logs", "expire", "--scope", "user", "--expiry", "3d"
    )


def test_system_scope_runs_when_writable(
    checkout: Path, calls: list[tuple[str, ...]], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A writable SYSTEM root rotates in place, without escalation."""
    monkeypatch.setenv("NUCLEUS_LOG_DIR", str(checkout / "user-logs"))
    monkeypatch.setenv("NUCLEUS_SYSTEM_LOG_DIR", str(checkout / "system-logs"))
    monkeypatch.setattr(logs.os, "access", lambda _path, _mode: True)
    assert logs.rotate_and_expire(checkout, options.Options(), sudo_prefix=()) == 0
    assert [call[5] for call in calls] == ["rotate", "expire", "rotate", "expire"]
    assert calls[2][7] == "system"


def test_unwritable_system_scope_escalates(
    checkout: Path,
    calls: list[tuple[str, ...]],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """An unwritable SYSTEM root is rotated by the helper under sudo."""
    monkeypatch.setenv("NUCLEUS_LOG_DIR", str(checkout / "user-logs"))
    monkeypatch.setenv("NUCLEUS_SYSTEM_LOG_DIR", str(checkout / "system-logs"))
    monkeypatch.setattr(logs.os, "access", lambda _path, _mode: False)
    monkeypatch.setattr(context, "is_root", lambda: False)
    assert (
        logs.rotate_and_expire(
            checkout, options.Options(), sudo_prefix=sudo.SUDO_PREFIX
        )
        == 0
    )
    out = capsys.readouterr().out
    assert "escalating" not in out
    assert "retrying with sudo" in out
    assert calls[-1] == (
        *sudo.SUDO_PREFIX,
        "env",
        f"{sudo.NONINTERACTIVE_ENV}=1",
        *command_argv(
            checkout / "src",
            "logs",
            "gc",
            "--scope",
            "system",
            "--max-size",
            "10000000",
            "--max-files",
            "4",
            "--compress",
            "true",
            "--expiry",
            "7d",
        ),
    )


def test_unwritable_system_scope_without_a_session_is_a_concrete_error(
    checkout: Path,
    calls: list[tuple[str, ...]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An unwritable SYSTEM scope with no sudo session fails clearly."""
    monkeypatch.setenv("NUCLEUS_LOG_DIR", str(checkout / "user-logs"))
    monkeypatch.setenv("NUCLEUS_SYSTEM_LOG_DIR", str(checkout / "system-logs"))
    monkeypatch.setattr(logs.os, "access", lambda _path, _mode: False)
    monkeypatch.setattr(context, "is_root", lambda: False)
    with pytest.raises(console.GcError, match="no sudo session is active"):
        logs.rotate_and_expire(checkout, options.Options(), sudo_prefix=())
    assert len(calls) == 2


def test_logs_children_keep_their_own_label(
    checkout: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every logs child runs unlabelled so its own gc prefix is not repeated."""
    labels: list[object] = []

    def run(argv: tuple[str, ...], **options: object) -> process.Completed:
        """Record the label each child carries and answer success."""
        labels.append(options["label"])
        return process.Completed(argv=tuple(argv), returncode=0, stdout="", stderr="")

    monkeypatch.setattr(logs.stream, "run", run)
    monkeypatch.setenv("NUCLEUS_LOG_DIR", str(checkout / "user-logs"))
    monkeypatch.setenv("NUCLEUS_SYSTEM_LOG_DIR", str(checkout / "system-logs"))
    monkeypatch.setattr(logs.os, "access", lambda _path, _mode: False)
    monkeypatch.setattr(context, "is_root", lambda: False)
    assert (
        logs.rotate_and_expire(
            checkout, options.Options(), sudo_prefix=sudo.SUDO_PREFIX
        )
        == 0
    )
    assert labels == ["", "", ""]


def test_last_failure_is_returned(
    checkout: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The step reports the last failing child's status."""
    monkeypatch.setenv("NUCLEUS_LOG_DIR", str(checkout / "logs"))
    monkeypatch.setenv("NUCLEUS_SYSTEM_LOG_DIR", str(checkout / "logs"))
    statuses = iter((2, 3))

    def run(argv: tuple[str, ...], **_options: object) -> process.Completed:
        """Stand in for the real child and answer its scripted status."""
        return process.Completed(
            argv=tuple(argv), returncode=next(statuses), stdout="", stderr=""
        )

    monkeypatch.setattr(logs.stream, "run", run)
    assert logs.rotate_and_expire(checkout, options.Options(), sudo_prefix=()) == 3


def test_missing_schema_default_returns_failure(
    checkout: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A registry without a readable default fails the step, not an empty value."""
    (checkout / "src" / "nucleus_svc" / "services.schema.json").write_text("{}")
    monkeypatch.setenv("NUCLEUS_LOG_DIR", str(checkout / "logs"))
    assert logs.rotate_and_expire(checkout, options.Options(), sudo_prefix=()) == 1
    captured = capsys.readouterr()
    assert "GC: error: maxSize default unreadable" in captured.err
    # WHY no fallback line: the step fails instead of rotating at a guessed size.
    assert "using the built-in" not in captured.err


def test_escalated_pass_failure_is_reported(
    checkout: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A nonzero escalated system pass status is returned by the logs step."""
    monkeypatch.setenv("NUCLEUS_LOG_DIR", str(checkout / "user-logs"))
    monkeypatch.setenv("NUCLEUS_SYSTEM_LOG_DIR", str(checkout / "system-logs"))
    monkeypatch.setattr(logs.os, "access", lambda _path, _mode: False)
    monkeypatch.setattr(context, "is_root", lambda: False)
    statuses = iter((0, 0, 4))

    def run(argv: tuple[str, ...], **_options: object) -> process.Completed:
        """Answer the user passes with zero and the escalated pass with 4."""
        return process.Completed(
            argv=tuple(argv), returncode=next(statuses), stdout="", stderr=""
        )

    monkeypatch.setattr(logs.stream, "run", run)
    assert (
        logs.rotate_and_expire(
            checkout, options.Options(), sudo_prefix=sudo.SUDO_PREFIX
        )
        == 4
    )
