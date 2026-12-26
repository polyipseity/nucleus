"""Behavioural tests for the activation zsh-completion deployment.

Each case drives ``completions.run`` against a temporary home directory and a
recorded process runner, so no real tool runs and no real completion directory is
touched.
"""

import os
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import TextIO

import pytest

from nucleus.core import process, stream
from nucleus_utils import clipboard, completions
from tests.src.nucleus_utils.support import invoke_utils, point_home

"""Public API of this test module (empty)."""
__all__ = ()

"""The completion directory every case asserts against, relative to the home."""
_COMPLETIONS = Path(".local/share/zsh/completions")

"""A fixed mtime for the generated files, so staleness is decided by the test."""
_NEW = 1_700_000_000

"""An mtime older than every generated file, for the binary side of a comparison."""
_OLD = _NEW - 60


def _binary(root: Path, name: str, mtime: int = _OLD) -> Path:
    """Write an executable stand-in for one tool and date it."""
    path = root / "bin" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/bin/sh\n", encoding="utf-8")
    path.chmod(0o755)
    os.utime(path, (mtime, mtime))
    return path


def _source(root: Path, names: Sequence[str]) -> Path:
    """Write a completions source tree carrying ``names``."""
    source = root / "zsh-src"
    source.mkdir()
    for name in names:
        (source / name).write_text("# committed\n", encoding="utf-8")
    return source


def _invoke(
    monkeypatch: pytest.MonkeyPatch,
    home: Path,
    binaries: Sequence[Path],
    source: Path,
    *,
    stdout: Mapping[str, str] | None = None,
    returncode: int = 0,
    stderr: str = "",
) -> list[tuple[str, ...]]:
    """Point the home at ``home``, record each child, and run the verb."""
    point_home(monkeypatch, home)
    calls: list[tuple[str, ...]] = []
    outputs = {} if stdout is None else dict(stdout)

    def fake(argv: Sequence[str], **_kwargs: object) -> process.Completed:
        """Record one child and answer it."""
        call = tuple(argv)
        calls.append(call)
        return process.Completed(
            argv=call,
            returncode=returncode,
            stdout=outputs.get(Path(call[0]).name, ""),
            stderr=stderr,
        )

    monkeypatch.setattr(completions.stream, "run", fake)
    assert (
        invoke_utils(completions, (*(str(path) for path in binaries), str(source))) == 0
    )
    return calls


def test_each_missing_completion_file_is_generated_by_its_tool(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Every tool writes its own file, and the step reports each one."""
    home = tmp_path / "home"
    binaries = [_binary(tmp_path, name) for name in ("bat", "bun", "fd")]
    binaries += [_binary(tmp_path, f"tool{index}") for index in range(6)]
    calls = _invoke(
        monkeypatch,
        home,
        binaries,
        _source(tmp_path, ("_nucleus",)),
        stdout={"bat": "#compdef bat\n", "fd": "#compdef fd\n"},
    )
    installed = home / _COMPLETIONS
    assert (installed / "_bat").read_text() == "#compdef bat\n"
    assert (installed / "_fd").read_text() == "#compdef fd\n"
    assert calls[0] == (str(binaries[0]), "--completion", "zsh")
    assert len(calls) == len(binaries)


def test_a_completion_newer_than_its_binary_is_left_alone(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A current file is not regenerated, so the tool never runs."""
    home = tmp_path / "home"
    installed = home / _COMPLETIONS
    installed.mkdir(parents=True)
    current = installed / "_bat"
    current.write_text("#compdef current\n", encoding="utf-8")
    os.utime(current, (_NEW, _NEW))
    binaries = [_binary(tmp_path, "bat", mtime=_OLD)]
    binaries += [_binary(tmp_path, f"tool{index}") for index in range(8)]
    calls = _invoke(monkeypatch, home, binaries, _source(tmp_path, ("_nucleus",)))
    assert all(call[0] != str(binaries[0]) for call in calls)
    assert current.read_text() == "#compdef current\n"


def test_a_completion_older_than_its_binary_is_regenerated(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A file older than the tool is replaced, which is the upgrade path."""
    home = tmp_path / "home"
    installed = home / _COMPLETIONS
    installed.mkdir(parents=True)
    stale = installed / "_bat"
    stale.write_text("#compdef stale\n", encoding="utf-8")
    os.utime(stale, (_OLD, _OLD))
    binaries = [_binary(tmp_path, "bat", mtime=_NEW)]
    binaries += [_binary(tmp_path, f"tool{index}") for index in range(8)]
    calls = _invoke(
        monkeypatch,
        home,
        binaries,
        _source(tmp_path, ("_nucleus",)),
        stdout={"bat": "#compdef fresh\n"},
    )
    assert calls[0] == (str(binaries[0]), "--completion", "zsh")
    assert stale.read_text() == "#compdef fresh\n"


def test_a_failing_generator_is_reported_and_leaves_no_file(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A broken subcommand skips with its reason and does not keep a stale file."""
    home = tmp_path / "home"
    installed = home / _COMPLETIONS
    installed.mkdir(parents=True)
    stale = installed / "_bat"
    stale.write_text("#compdef stale\n", encoding="utf-8")
    os.utime(stale, (_OLD, _OLD))
    binaries = [_binary(tmp_path, "bat", mtime=_NEW)]
    binaries += [_binary(tmp_path, f"tool{index}") for index in range(8)]
    _invoke(
        monkeypatch,
        home,
        binaries,
        _source(tmp_path, ("_nucleus",)),
        returncode=1,
        stderr="bat: unknown flag\nmore detail\n",
    )
    captured = capsys.readouterr()
    assert "utils: warning: generating _bat: failed, skipping (more detail)" in (
        captured.err
    )
    assert not stale.exists()


def test_a_missing_binary_fails_the_step(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A store path the caller named but the store lacks is a call-site defect."""
    home = tmp_path / "home"
    binaries = [_binary(tmp_path, name) for name in ("bat", "bun", "fd")]
    binaries += [_binary(tmp_path, f"tool{index}") for index in range(5)]
    missing = tmp_path / "bin" / "absent"
    source = _source(tmp_path, ("_nucleus",))
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setattr(
        completions.stream,
        "run",
        lambda argv, **_kwargs: process.Completed(
            argv=tuple(argv), returncode=0, stdout="", stderr=""
        ),
    )
    argv = (*(str(path) for path in binaries), str(missing), str(source))
    assert invoke_utils(completions, argv) == 1
    assert f"utils: error: generating _uv: no such binary {missing}" in (
        capsys.readouterr().err
    )


def test_the_committed_nucleus_files_are_copied_without_generation(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Only ``_nucleus*`` files are copied, and nothing else in the tree is."""
    home = tmp_path / "home"
    binaries = [_binary(tmp_path, f"tool{index}") for index in range(9)]
    source = _source(tmp_path, ("_nucleus", "_nucleus-local", "README.md"))
    _invoke(monkeypatch, home, binaries, source)
    installed = home / _COMPLETIONS
    assert not (installed / "README.md").exists()
    assert (installed / "_nucleus").read_text() == "# committed\n"
    assert (installed / "_nucleus-local").read_text() == "# committed\n"


def test_an_empty_completions_source_fails_the_step(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A source tree carrying no ``_nucleus*`` file is reported, not ignored."""
    home = tmp_path / "home"
    binaries = [_binary(tmp_path, f"tool{index}") for index in range(9)]
    source = tmp_path / "empty"
    source.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setattr(
        completions.stream,
        "run",
        lambda argv, **_kwargs: process.Completed(
            argv=tuple(argv), returncode=0, stdout="", stderr=""
        ),
    )
    assert (
        invoke_utils(completions, (*(str(path) for path in binaries), str(source))) == 1
    )
    assert f"utils: error: no committed completions under {source}" in (
        capsys.readouterr().err
    )


def test_a_wrong_argument_count_prints_the_usage(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The verb takes exactly the nine tool binaries and the source directory."""
    assert invoke_utils(completions, ("only-one",)) == 2
    assert "install-zsh-completions" in capsys.readouterr().err


def test_help_prints_the_usage(capsys: pytest.CaptureFixture[str]) -> None:
    """``--help`` is harmless and prints the argument contract."""
    assert invoke_utils(completions, ("--help",)) == 0
    assert "install-zsh-completions" in capsys.readouterr().out


def test_clipboard_and_completions_announce_without_polluting_stdout(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Both waits stream to stderr, leaving their machine stdout clean."""
    child = (
        "import sys; sys.stdin.read(); "
        "sys.stdout.write('CLIP-OUT\\n'); sys.stderr.write('CLIP-ERR\\n')"
    )
    monkeypatch.setattr(
        clipboard, "backend", lambda _environ: (sys.executable, "-c", child)
    )
    clipboard.copy("clip-body", environ={})
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "copy-to-clipboard: running " in captured.err
    assert "copy-to-clipboard: CLIP-OUT" in captured.err
    assert "copy-to-clipboard: CLIP-ERR" in captured.err

    real_run = stream.run
    calls: list[tuple[tuple[str, ...], dict[str, object]]] = []

    def run(
        argv: Sequence[str],
        *,
        display: stream.Display,
        label: str,
        check: bool,
        out: TextIO | None,
        err: TextIO | None,
    ) -> process.Completed:
        """Record the completion argv and run a portable stand-in with its options."""
        calls.append(
            (
                tuple(argv),
                {
                    "display": display,
                    "label": label,
                    "check": check,
                    "out": out,
                    "err": err,
                },
            )
        )
        return real_run(
            (
                sys.executable,
                "-c",
                (
                    "import sys; sys.stdout.write('completion-body'); "
                    "sys.stderr.write('completion-error\\n')"
                ),
            ),
            display=display,
            label=label,
            check=check,
            out=out,
            err=err,
        )

    monkeypatch.setattr(completions.stream, "run", run)
    target = tmp_path / "completions"
    target.mkdir()
    binary = tmp_path / "tool"
    binary.write_text("#!/bin/sh\n", encoding="utf-8")
    assert completions._generate_if_stale(
        binary, target, completions.Generation("tool", ("--flags",))
    )
    captured = capsys.readouterr()
    assert "completion-body" not in captured.out
    assert "install-zsh-completions: running " in captured.err
    assert "install-zsh-completions: completion-body" in captured.err
    assert "install-zsh-completions: completion-error" in captured.err
    assert calls == [
        (
            (str(binary), "--flags"),
            {
                "display": stream.Display.LIVE,
                "label": "install-zsh-completions",
                "check": False,
                "out": sys.stderr,
                "err": sys.stderr,
            },
        )
    ]
    assert (target / "_tool").read_text(encoding="utf-8") == "completion-body"
