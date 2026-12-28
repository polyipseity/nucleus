"""Behaviour of ``nucleus utils shell filter-nix-dev-env`` and its filter."""

import io
import sys
import types

import pytest

from nucleus.core import process, stream
from nucleus.core.cli import render_help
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
