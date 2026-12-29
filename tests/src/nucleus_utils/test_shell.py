"""Behaviour of ``nucleus utils shell filter-nix-dev-env`` and its filter."""

import io
import sys
import types
from pathlib import Path

import pytest

from nucleus.core import process, stream
from nucleus.core.cli import render_help
from nucleus_logs import activity, schemas
from nucleus_utils import shell
from nucleus_utils.spec import COMMAND_SPEC
from tests.src.nucleus_utils.support import invoke_utils

"""Public API of this test module (empty)."""
__all__ = ()


def test_assignment_lines_are_dropped() -> None:
    """Each variable's assignment line is removed from the stream."""
    text = (
        "DEVELOPER_DIR=/nix/store/sdk\n"
        "export PATH=/bin\n"
        "SDKROOT=/nix/store/sdk/SDKs/MacOSX.sdk\n"
        "NIX_APPLE_SDK_VERSION=14.4\n"
    )

    assert shell.filter_nix_dev_env(text) == "export PATH=/bin\n"


def test_export_and_unset_lines_are_dropped() -> None:
    """The bare export and unset forms are removed for all three variables."""
    text = (
        "export DEVELOPER_DIR\n"
        "export SDKROOT\n"
        "export NIX_APPLE_SDK_VERSION\n"
        "unset DEVELOPER_DIR\n"
        "unset SDKROOT\n"
        "unset NIX_APPLE_SDK_VERSION\n"
        "export KEEP_ME\n"
    )

    assert shell.filter_nix_dev_env(text) == "export KEEP_ME\n"


def test_only_the_exact_variable_lines_are_dropped() -> None:
    """Near misses such as suffixed names or assignments keep their line."""
    text = (
        "export DEVELOPER_DIR=/nix/store/sdk\n"
        "export SDKROOT_EXTRA\n"
        "DEVELOPER_DIRECTORY=/tmp\n"
        "unset SDKROOT_EXTRA\n"
    )

    assert shell.filter_nix_dev_env(text) == text


def test_unrelated_lines_are_preserved() -> None:
    """Ordinary environment lines pass through unchanged."""
    text = "declare -x HOME=/home/user\nexport FOO=bar\nfoo=bar\n"

    assert shell.filter_nix_dev_env(text) == text


def test_unicode_and_line_endings_are_preserved() -> None:
    """Unicode text, CRLF endings, and a missing final newline survive."""
    text = "export GREETING=你好\r\nSDKROOT=/sdk\r\nexport NOTE=a\u2028b\nlast=naïve"

    assert shell.filter_nix_dev_env(text) == (
        "export GREETING=你好\r\nexport NOTE=a\u2028b\nlast=naïve"
    )


def test_empty_input_stays_empty() -> None:
    """No output lines means no output bytes."""
    assert shell.filter_nix_dev_env("") == ""


def test_the_verb_filters_stdin_bytes_to_stdout_bytes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The command boundary preserves CRLF and undecodable bytes."""
    raw = b"SDKROOT=/sdk\r\nexport GREETING=\xe4\xbd\xa0\xe5\xa5\xbd\r\nBAD=\xff\n"
    stdin = types.SimpleNamespace(buffer=io.BytesIO(raw))
    stdout = types.SimpleNamespace(buffer=io.BytesIO())
    monkeypatch.setattr(sys, "stdin", stdin)
    monkeypatch.setattr(sys, "stdout", stdout)

    assert invoke_utils(shell, ("filter-nix-dev-env",)) == 0
    assert stdout.buffer.getvalue() == (
        b"export GREETING=\xe4\xbd\xa0\xe5\xa5\xbd\r\nBAD=\xff\n"
    )


def test_the_verb_refuses_arguments(capsys: pytest.CaptureFixture[str]) -> None:
    """The verb takes no arguments and prints its usage on a misuse."""
    assert invoke_utils(shell, ("filter-nix-dev-env", "extra")) == 2
    assert capsys.readouterr().err != ""


def test_usage_lists_the_verb() -> None:
    """The help text names the verb a direnv hook calls."""
    assert "filter-nix-dev-env" in render_help(COMMAND_SPEC, command=("shell",))


def test_usage_lists_hook_and_log_without_the_removed_verb() -> None:
    """The shell usage names the renamed hook verb and the log verb."""
    help_text = render_help(COMMAND_SPEC, command=("shell",))
    assert "hook" in help_text
    assert "log" in help_text
    assert "zsh-hook" not in help_text


@pytest.mark.parametrize("event", ("startup", "chpwd", "precmd"))
def test_hook_forwards_each_event_to_the_handler(
    event: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The hook verb accepts the three startup events and forwards the directory."""
    calls: list[tuple[str, str]] = []

    def fake_hook(selected: str, pwd: str) -> int:
        """Record the event and directory and succeed."""
        calls.append((selected, pwd))
        return 0

    monkeypatch.setattr(shell.shell_startup, "run_zsh_hook", fake_hook)
    assert invoke_utils(shell, ("hook", event, "/work")) == 0
    assert calls == [(event, "/work")]


def test_hook_refuses_the_removed_verb_and_invalid_arguments(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The old zsh-hook verb and bad hook arguments are usage errors."""
    assert invoke_utils(shell, ("zsh-hook", "startup", "/tmp")) == 2
    assert capsys.readouterr().err != ""
    assert invoke_utils(shell, ("hook", "bogus", "/tmp")) == 2
    assert capsys.readouterr().err != ""
    assert invoke_utils(shell, ("hook", "chpwd")) == 2
    assert capsys.readouterr().err != ""


@pytest.mark.parametrize(
    "integration",
    sorted(schemas.PLAIN_LOG_INTEGRATIONS.values()),
)
@pytest.mark.parametrize("level", ("notice", "warning", "error"))
def test_log_writes_one_plain_line_and_prints_nothing(
    integration: str,
    level: str,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The log verb appends one plain line and writes no terminal output."""
    monkeypatch.setenv("NUCLEUS_LOG_DIR", str(tmp_path))

    assert invoke_utils(shell, ("log", integration, level, "hello", "world")) == 0

    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == ""
    log_name = schemas.plain_log_for_integration(integration)
    assert log_name is not None
    path = tmp_path / f"{log_name}.log"
    lines = path.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1
    record = activity.decode_plain(log_name, lines[0], path=str(path), line_number=1)
    assert record.integration == integration
    assert record.level == level
    assert record.message == "hello world"


@pytest.mark.parametrize(
    "args",
    (
        ("log", "mystery", "notice", "hello"),
        ("log", "shell", "debug", "hello"),
        ("log", "shell", "notice"),
        ("log", "shell"),
        ("log",),
    ),
)
def test_log_refuses_invalid_arguments(
    args: tuple[str, ...],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """An invalid integration, level, or missing argument is a usage error."""
    monkeypatch.setenv("NUCLEUS_LOG_DIR", str(tmp_path))

    assert invoke_utils(shell, args) == 2

    assert capsys.readouterr().err != ""
    assert list(tmp_path.iterdir()) == []


def test_run_nix_uses_the_live_runner(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """run-nix hands the command to the live runner with its label and env."""
    calls: list[tuple[tuple[str, ...], dict[str, object]]] = []

    def fake_run(argv: tuple[str, ...], **options: object) -> process.Completed:
        """Record the delegation and succeed."""
        calls.append((argv, options))
        return process.Completed(argv=argv, returncode=0, stdout="", stderr="")

    monkeypatch.setattr(shell.stream, "run", fake_run)
    assert invoke_utils(shell, ("run-nix", "nix", "--version")) == 0
    argv, options = calls[0]
    assert argv == ("nix", "--version")
    assert options["display"] is stream.Display.LIVE
    assert options["label"] == "run-nix"
    assert isinstance(options["env"], dict)


def test_run_nix_returns_the_first_status_when_the_retry_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """run-nix consumes the returned Completed and keeps the first attempt's status."""
    first = process.Completed(
        argv=("nix", "build"),
        returncode=42,
        stdout="",
        stderr="error: don't know how to recreate store derivation '/nix/store/a.drv'\n",
    )
    retry = process.Completed(
        argv=("nix", "build"), returncode=9, stdout="", stderr="retry failed\n"
    )
    results = iter([first, retry])
    monkeypatch.setattr(shell.stream, "run", lambda argv, **options: next(results))
    assert invoke_utils(shell, ("run-nix", "nix", "build")) == 42
