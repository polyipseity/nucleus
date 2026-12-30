"""Behavioural tests for the activation zsh-completion deployment.

Each case drives ``completions.run`` against a temporary home directory and a
recorded process runner, so no real tool runs and no real completion directory is
touched.
"""

import json
import os
import stat
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from types import SimpleNamespace
from typing import TextIO

if sys.platform != "win32":
    import grp
    import pwd

import pytest

from nucleus.core import process, stream
from nucleus_logs import activity
from nucleus_utils import clipboard, completions
from tests.scripts_support import require_tool
from tests.src.nucleus_logs import schema_support
from tests.src.nucleus_utils.support import invoke_utils, point_home

"""Public API of this test module (empty)."""
__all__ = ()

"""The completion directory every case asserts against, relative to the home."""
_COMPLETIONS = Path(".local/share/zsh/completions")

"""A fixed mtime for the generated files, so staleness is decided by the test."""
_NEW = 1_700_000_000

"""An mtime older than every generated file, for the binary side of a comparison."""
_OLD = _NEW - 60

"""The plain log file name for completion activity."""
_PLAIN_LOG = "shell-completions.log"

"""The plain log identity for completion activity."""
_PLAIN_IDENTITY = "shell-completions"

"""The structured event log file name for completion activity."""
_EVENT_LOG = "shell-completions.events.log"

"""The structured event log identity for completion activity."""
_EVENT_IDENTITY = "shell-completions.events"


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


def _read_text(path: Path) -> str:
    """Return ``path`` content, tolerating a read-only mode on the file itself."""
    descriptor = os.open(path, os.O_RDONLY)
    try:
        with os.fdopen(descriptor, "r", encoding="utf-8") as handle:
            return handle.read()
    except Exception:
        os.close(descriptor)
        raise


def _read_lines(log_dir: Path, name: str) -> list[str]:
    """Return the lines in ``name`` under ``log_dir``, or an empty list."""
    path = log_dir / name
    if not path.exists():
        return []
    return path.read_text(encoding="utf-8").splitlines()


def _decoded_event_lines(log_dir: Path) -> list[activity.CompletionRecord]:
    """Decode every structured completion event line through the Task 2 reader."""
    path = log_dir / _EVENT_LOG
    if not path.exists():
        return []
    records: list[activity.CompletionRecord] = []
    for index, line in enumerate(
        path.read_text(encoding="utf-8").splitlines(), start=1
    ):
        decoded = activity.decode_line(
            _EVENT_IDENTITY, line, path=str(path), line_number=index
        )
        assert isinstance(decoded, activity.CompletionRecord)
        records.append(decoded)
    return records


def _assert_replacement_mode(path: Path) -> None:
    """Assert that a replaced read-only target has the readable default mode."""
    if sys.platform != "win32":
        assert stat.S_IMODE(path.stat().st_mode) == 0o644
        assert path.stat().st_mode & stat.S_IRUSR
    else:
        # WHY no exact POSIX octal assertion: Windows exposes only its read-only
        # attribute in st_mode, so the 0o644 default is not observable there.
        assert path.stat().st_mode & stat.S_IREAD
    assert os.access(path, os.R_OK)


def _run_with(
    monkeypatch: pytest.MonkeyPatch,
    home: Path,
    binaries: Sequence[Path],
    source: Path,
    *,
    stdout: Mapping[str, str] | None = None,
    returncode: int = 0,
    stderr: str = "",
) -> tuple[int, list[tuple[str, ...]]]:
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
    status = invoke_utils(completions, (*(str(path) for path in binaries), str(source)))
    return status, calls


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
    status, calls = _run_with(
        monkeypatch,
        home,
        binaries,
        source,
        stdout=stdout,
        returncode=returncode,
        stderr=stderr,
    )
    assert status == 0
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


def test_a_failing_generator_warns_keeps_existing_file_and_logs(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A broken subcommand warns, preserves the existing file, and logs a warning."""
    home = tmp_path / "home"
    log_dir = tmp_path / "logs"
    monkeypatch.setenv("NUCLEUS_LOG_DIR", str(log_dir))
    installed = home / _COMPLETIONS
    installed.mkdir(parents=True)
    stale = installed / "_bat"
    stale.write_text("#compdef stale\n", encoding="utf-8")
    os.utime(stale, (_OLD, _OLD))
    # WHY precreate the other completions: the fake runner fails every tool, so
    # only the stale bat target may produce the single warning under test.
    for name in ("bun", "fd", "gh", "opencode", "ruff", "rustup", "typst", "uv"):
        current = installed / f"_{name}"
        current.write_text(f"# {name}\n", encoding="utf-8")
        os.utime(current, (_NEW, _NEW))
    binaries = [_binary(tmp_path, "bat", mtime=_NEW)]
    binaries += [_binary(tmp_path, f"tool{index}") for index in range(8)]
    status, _calls = _run_with(
        monkeypatch,
        home,
        binaries,
        _source(tmp_path, ("_nucleus",)),
        returncode=1,
        stderr="bat: unknown flag\nmore detail\n",
    )
    assert status == 0
    captured = capsys.readouterr()
    assert (
        "nucleus: completions: warning: generating _bat: failed, skipping (more detail)"
        in (captured.err)
    )
    assert "done" not in captured.err
    assert "done" not in captured.out
    assert stale.read_text(encoding="utf-8") == "#compdef stale\n"
    assert list(installed.glob(".*_bat*.tmp")) == []
    records = _decoded_event_lines(log_dir)
    warnings = [record for record in records if record.outcome == "warning"]
    assert len(warnings) == 1
    assert warnings[0].kind == "generation"
    assert warnings[0].target == str(stale)
    assert warnings[0].message is not None
    assert "more detail" in warnings[0].message
    plain = "\n".join(_read_lines(log_dir, _PLAIN_LOG))
    assert "warning: generating _bat: failed, skipping (more detail)" in plain


def test_a_generator_the_os_refuses_to_start_warns_and_keeps_the_existing_file(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A generator that cannot be started warns and leaves the existing file intact."""
    home = tmp_path / "home"
    log_dir = tmp_path / "logs"
    monkeypatch.setenv("NUCLEUS_LOG_DIR", str(log_dir))
    installed = home / _COMPLETIONS
    installed.mkdir(parents=True)
    stale = installed / "_bat"
    stale.write_text("#compdef stale\n", encoding="utf-8")
    os.utime(stale, (_OLD, _OLD))
    # WHY precreate the other completions: only the stale bat target may run, so
    # only its unstartable child may produce the single warning under test.
    for name in ("bun", "fd", "gh", "opencode", "ruff", "rustup", "typst", "uv"):
        current = installed / f"_{name}"
        current.write_text(f"# {name}\n", encoding="utf-8")
        os.utime(current, (_NEW, _NEW))
    binaries = [_binary(tmp_path, "bat", mtime=_NEW)]
    binaries += [_binary(tmp_path, f"tool{index}") for index in range(8)]
    source = _source(tmp_path, ("_nucleus",))
    point_home(monkeypatch, home)

    refusal = PermissionError(13, "Permission denied", str(binaries[0]))

    def refuse(_argv: Sequence[str], **_kwargs: object) -> process.Completed:
        """Refuse to start the child, as a lost executable bit does."""
        raise refusal

    monkeypatch.setattr(completions.stream, "run", refuse)
    argv = (*(str(path) for path in binaries), str(source))
    status = invoke_utils(completions, argv)
    captured = capsys.readouterr()
    assert status == 0
    assert (
        "nucleus: completions: warning: generating _bat: could not run" in captured.err
    )
    assert str(stale) not in captured.out
    assert stale.read_text(encoding="utf-8") == "#compdef stale\n"
    assert list(installed.glob(".*_bat*.tmp")) == []
    records = _decoded_event_lines(log_dir)
    warnings = [record for record in records if record.outcome == "warning"]
    assert len(warnings) == 1
    assert warnings[0].kind == "generation"
    assert warnings[0].target == str(stale)
    assert warnings[0].tool == "bat"
    assert warnings[0].message is not None
    assert "could not run" in warnings[0].message
    plain_lines = (
        (log_dir / _PLAIN_LOG).read_text(encoding="utf-8").splitlines(keepends=True)
    )
    warned = [line for line in plain_lines if " generating " in line]
    assert len(warned) == 1
    line = warned[0]
    body = line.removesuffix("\n")
    decoded = activity.decode_plain(
        _PLAIN_IDENTITY,
        body,
        path=str(log_dir / _PLAIN_LOG),
        line_number=plain_lines.index(line) + 1,
    )
    timestamp = body.split(" ", 1)[0]
    assert decoded.timestamp == timestamp
    assert line == (
        f"{timestamp} nucleus: completions: warning: generating _bat: could not run, "
        f"skipping ({refusal})\n"
    )


def test_a_missing_binary_fails_the_step(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A store path the caller named but the store lacks is a call-site defect."""
    home = tmp_path / "home"
    log_dir = tmp_path / "logs"
    monkeypatch.setenv("NUCLEUS_LOG_DIR", str(log_dir))
    binaries = [_binary(tmp_path, name) for name in ("bat", "bun", "fd")]
    binaries += [_binary(tmp_path, f"tool{index}") for index in range(5)]
    missing = tmp_path / "bin" / "absent"
    source = _source(tmp_path, ("_nucleus",))
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(home / ".config"))
    monkeypatch.setenv("XDG_DATA_HOME", str(home / ".local" / "share"))
    monkeypatch.setattr(
        completions.stream,
        "run",
        lambda argv, **_kwargs: process.Completed(
            argv=tuple(argv), returncode=0, stdout="", stderr=""
        ),
    )
    argv = (*(str(path) for path in binaries), str(missing), str(source))
    assert invoke_utils(completions, argv) == 1
    captured = capsys.readouterr().err
    assert "nucleus: completions: error: generating _uv: no such binary" in captured
    assert str(missing) in captured
    records = _decoded_event_lines(log_dir)
    errors = [record for record in records if record.outcome == "error"]
    assert errors
    assert any(str(missing) in (record.message or "") for record in errors)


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
    log_dir = tmp_path / "logs"
    monkeypatch.setenv("NUCLEUS_LOG_DIR", str(log_dir))
    binaries = [_binary(tmp_path, f"tool{index}") for index in range(9)]
    source = tmp_path / "empty"
    source.mkdir()
    point_home(monkeypatch, home)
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
    captured = capsys.readouterr().err
    assert "nucleus: completions: error: no committed completions under" in captured
    assert str(source) in captured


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


def test_clipboard_and_completions_stream_without_polluting_stdout(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Child output streams to stderr while the completion notice stays on stdout."""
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
    assert captured.err.count("copy-to-clipboard: ") == 2
    assert "copy-to-clipboard: CLIP-OUT" in captured.err
    assert "copy-to-clipboard: CLIP-ERR" in captured.err
    assert "copy-to-clipboard: running" not in captured.err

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

    monkeypatch.setenv("NUCLEUS_LOG_DIR", str(tmp_path / "logs"))
    monkeypatch.setattr(completions.stream, "run", run)
    target = tmp_path / "completions"
    target.mkdir()
    binary = tmp_path / "tool"
    binary.write_text("#!/bin/sh\n", encoding="utf-8")
    reporter = completions._reporter()
    assert completions._generate_if_stale(
        binary, target, completions.Generation("tool", ("--flags",)), reporter
    )
    captured = capsys.readouterr()
    assert "completion-body" not in captured.out
    assert "nucleus: completions: generated _tool" in captured.out
    assert "nucleus: completions: generated _tool" not in captured.err
    assert "completion-body" in captured.err
    assert "completion-error" in captured.err
    assert calls == [
        (
            (str(binary), "--flags"),
            {
                "display": stream.Display.LIVE,
                "label": "completions",
                "check": False,
                "out": sys.stderr,
                "err": sys.stderr,
            },
        )
    ]
    assert (target / "_tool").read_text(encoding="utf-8") == "completion-body"


def test_read_only_deployed_target_is_replaced_atomically(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A read-only committed target is replaced through its writable parent."""
    home = tmp_path / "home"
    log_dir = tmp_path / "logs"
    monkeypatch.setenv("NUCLEUS_LOG_DIR", str(log_dir))
    binaries = [_binary(tmp_path, f"tool{index}") for index in range(9)]
    source = _source(tmp_path, ("_nucleus",))
    (source / "_nucleus").write_text("# new\n", encoding="utf-8")
    installed = home / _COMPLETIONS
    installed.mkdir(parents=True)
    target = installed / "_nucleus"
    target.write_text("# old\n", encoding="utf-8")
    os.chmod(target, 0o444)
    try:
        status, _calls = _run_with(monkeypatch, home, binaries, source)
        assert status == 0
        assert _read_text(target) == "# new\n"
        _assert_replacement_mode(target)
        assert list(installed.glob(".*_nucleus*.tmp")) == []
        captured = capsys.readouterr()
        assert "nucleus: completions: deployed _nucleus" in captured.out
        assert captured.err == ""
        assert "done" not in captured.err
        assert "done" not in captured.out
    finally:
        if target.exists():
            os.chmod(target, 0o644)


def test_read_only_generated_target_is_replaced_atomically(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """A read-only generated target is replaced without leaving temp files."""
    home = tmp_path / "home"
    log_dir = tmp_path / "logs"
    monkeypatch.setenv("NUCLEUS_LOG_DIR", str(log_dir))
    installed = home / _COMPLETIONS
    installed.mkdir(parents=True)
    stale = installed / "_bat"
    stale.write_text("#compdef stale\n", encoding="utf-8")
    os.utime(stale, (_OLD, _OLD))
    os.chmod(stale, 0o444)
    binaries = [_binary(tmp_path, "bat", mtime=_NEW)]
    binaries += [_binary(tmp_path, f"tool{index}") for index in range(8)]
    try:
        status, calls = _run_with(
            monkeypatch,
            home,
            binaries,
            _source(tmp_path, ("_nucleus",)),
            stdout={"bat": "#compdef fresh\n"},
        )
        assert status == 0
        assert calls[0] == (str(binaries[0]), "--completion", "zsh")
        assert _read_text(stale) == "#compdef fresh\n"
        _assert_replacement_mode(stale)
        assert list(installed.glob(".*_bat*.tmp")) == []
    finally:
        if stale.exists():
            os.chmod(stale, 0o644)


def test_windows_read_only_target_retries_replace_once(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A Windows read-only refusal is retried once after clearing write protection."""
    target = tmp_path / "_bat"
    target.write_text("# old\n", encoding="utf-8")
    os.chmod(target, 0o444)
    real_replace = os.replace
    attempts = 0

    def replace(source: Path, destination: Path) -> None:
        """Refuse the first replace, then delegate to the real atomic replace."""
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise PermissionError("target is read-only")
        real_replace(source, destination)

    monkeypatch.setattr(completions, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(completions.os, "replace", replace)
    try:
        completions._replace_atomic(target, b"# new\n")
        assert attempts == 2
        assert _read_text(target) == "# new\n"
        _assert_replacement_mode(target)
        assert list(tmp_path.glob(".*_bat*.tmp")) == []
    finally:
        if target.exists():
            os.chmod(target, 0o644)


def test_windows_read_only_retry_failure_restores_mode_and_logs_diagnostic(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A failed read-only retry cleans up, restores the mode, and reports diagnostics."""
    target = tmp_path / "_nucleus"
    target.write_text("# old\n", encoding="utf-8")
    os.chmod(target, 0o444)
    log_dir = tmp_path / "logs"
    monkeypatch.setenv("NUCLEUS_LOG_DIR", str(log_dir))
    attempts = 0

    def replace(_source: Path, _destination: Path) -> None:
        """Refuse every replace to exercise the diagnostic failure path."""
        nonlocal attempts
        attempts += 1
        raise PermissionError("target is read-only")

    monkeypatch.setattr(completions, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(completions.os, "replace", replace)
    reporter = completions._reporter()
    try:
        assert not completions._write_content(
            reporter,
            kind="deployment",
            target_path=target,
            data=b"# new\n",
            changed_message="deployed _nucleus",
            unchanged_message="unchanged _nucleus",
        )
        assert attempts == 2
        assert _read_text(target) == "# old\n"
        if sys.platform != "win32":
            assert stat.S_IMODE(target.stat().st_mode) == 0o444
        else:
            assert not target.stat().st_mode & stat.S_IWRITE
        assert list(tmp_path.glob(".*_nucleus*.tmp")) == []
        captured = capsys.readouterr()
        assert "nucleus: completions: error: could not write" in captured.err
        assert str(target) in captured.err
        assert str(tmp_path) in captured.err
        assert "parent_mode=" in captured.err
        records = _decoded_event_lines(log_dir)
        errors = [record for record in records if record.outcome == "error"]
        assert len(errors) == 1
        assert errors[0].kind == "deployment"
        assert errors[0].target == str(target)
        assert errors[0].message is not None
        assert "parent_mode=" in errors[0].message
    finally:
        if target.exists():
            os.chmod(target, 0o644)


def test_unwritable_target_directory_reports_actionable_diagnostic(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A non-writable completion directory fails with path, mode, and owner detail."""
    if hasattr(os, "getuid") and os.getuid() == 0:
        pytest.skip("directory mode enforcement is not reliable as root")
    home = tmp_path / "home"
    log_dir = tmp_path / "logs"
    monkeypatch.setenv("NUCLEUS_LOG_DIR", str(log_dir))
    installed = home / _COMPLETIONS
    installed.mkdir(parents=True)
    os.chmod(installed, 0o555)
    if os.access(installed, os.W_OK):
        os.chmod(installed, 0o755)
        pytest.skip("platform cannot enforce a non-writable directory for this user")
    binaries = [_binary(tmp_path, f"tool{index}") for index in range(9)]
    source = _source(tmp_path, ("_nucleus",))
    try:
        status, _calls = _run_with(monkeypatch, home, binaries, source)
        captured = capsys.readouterr().err
    finally:
        os.chmod(installed, 0o755)
    assert status == 1
    assert "nucleus: completions: error:" in captured
    assert str(installed / "_nucleus") in captured
    assert str(installed) in captured
    assert "0555" in captured
    if sys.platform != "win32":
        if hasattr(pwd, "getpwuid") and hasattr(grp, "getgrgid"):
            owner = pwd.getpwuid(installed.stat().st_uid).pw_name
            group = grp.getgrgid(installed.stat().st_gid).gr_name
            assert owner in captured
            assert group in captured
    assert list(installed.glob(".*.tmp")) == []


def test_an_unwritable_parent_reports_could_not_create(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A parent the run cannot create in fails with a create diagnostic."""
    if hasattr(os, "getuid") and os.getuid() == 0:
        pytest.skip("directory mode enforcement is not reliable as root")
    home = tmp_path / "home"
    log_dir = tmp_path / "logs"
    monkeypatch.setenv("NUCLEUS_LOG_DIR", str(log_dir))
    share = home / ".local" / "share"
    share.mkdir(parents=True)
    os.chmod(share, 0o555)
    if os.access(share, os.W_OK):
        os.chmod(share, 0o755)
        pytest.skip("platform cannot enforce a non-writable directory for this user")
    target = share / "zsh" / "completions"
    binaries = [_binary(tmp_path, f"tool{index}") for index in range(9)]
    source = _source(tmp_path, ("_nucleus",))
    try:
        status, calls = _run_with(monkeypatch, home, binaries, source)
        captured = capsys.readouterr().err
    finally:
        os.chmod(share, 0o755)
    assert status == 1
    assert calls == []
    assert (
        "nucleus: completions: error: could not create completions directory:"
        in captured
    )
    assert str(share / "zsh") in captured
    assert list(share.iterdir()) == []
    records = _decoded_event_lines(log_dir)
    errors = [record for record in records if record.outcome == "error"]
    assert len(errors) == 1
    assert errors[0].kind == "deployment"
    assert errors[0].target == str(target)
    assert errors[0].message is not None
    assert "could not create" in errors[0].message


def test_unchanged_completions_are_silent_but_logged(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Identical content is logged as unchanged and produces no terminal noise."""
    home = tmp_path / "home"
    log_dir = tmp_path / "logs"
    monkeypatch.setenv("NUCLEUS_LOG_DIR", str(log_dir))
    installed = home / _COMPLETIONS
    installed.mkdir(parents=True)
    binaries: list[Path] = []
    for index, name in enumerate(
        ("bat", "bun", "fd", "gh", "opencode", "ruff", "rustup", "typst", "uv")
    ):
        binary = _binary(tmp_path, name, mtime=_OLD)
        binaries.append(binary)
        target = installed / f"_{name}"
        target.write_text(f"# {name}\n", encoding="utf-8")
        os.utime(target, (_NEW + index, _NEW + index))
    source = _source(tmp_path, ("_nucleus",))
    (installed / "_nucleus").write_text("# committed\n", encoding="utf-8")
    status, calls = _run_with(monkeypatch, home, binaries, source)
    assert status == 0
    assert calls == []
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == ""
    plain_lines = (
        (log_dir / _PLAIN_LOG).read_text(encoding="utf-8").splitlines(keepends=True)
    )
    assert plain_lines
    expected = [
        f"unchanged _{name}"
        for name in (
            "bat",
            "bun",
            "fd",
            "gh",
            "opencode",
            "ruff",
            "rustup",
            "typst",
            "uv",
            "nucleus",
        )
    ]
    assert len(plain_lines) == len(expected)
    for line_number, (line, message) in enumerate(
        zip(plain_lines, expected, strict=True), start=1
    ):
        body = line.removesuffix("\n")
        decoded = activity.decode_plain(
            _PLAIN_IDENTITY,
            body,
            path=str(log_dir / _PLAIN_LOG),
            line_number=line_number,
        )
        timestamp = body.split(" ", 1)[0]
        assert decoded.timestamp == timestamp
        assert line == f"{timestamp} nucleus: completions: {message}\n"
    records = _decoded_event_lines(log_dir)
    assert records
    assert all(record.outcome == "unchanged" for record in records)
    kinds = {record.kind for record in records}
    assert kinds == {"generation", "deployment"}


def test_changed_completions_print_and_log_without_done(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Changed files print the integration prefix and omit the old done line."""
    home = tmp_path / "home"
    log_dir = tmp_path / "logs"
    monkeypatch.setenv("NUCLEUS_LOG_DIR", str(log_dir))
    binaries = [_binary(tmp_path, name) for name in ("bat", "bun", "fd")]
    binaries += [_binary(tmp_path, f"tool{index}") for index in range(6)]
    status, _calls = _run_with(
        monkeypatch,
        home,
        binaries,
        _source(tmp_path, ("_nucleus",)),
        stdout={"bat": "#compdef bat\n", "fd": "#compdef fd\n"},
    )
    assert status == 0
    captured = capsys.readouterr()
    assert "nucleus: completions:" in captured.out
    assert captured.err == ""
    assert "done" not in captured.err.lower()
    assert "done" not in captured.out.lower()
    records = _decoded_event_lines(log_dir)
    outcomes = {record.outcome for record in records}
    assert "changed" in outcomes


def test_completion_logs_decode_and_validate_against_schemas(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Plain and structured completion logs decode and validate through Task 2 contracts."""
    checker = require_tool("check-jsonschema")
    home = tmp_path / "home"
    log_dir = tmp_path / "logs"
    monkeypatch.setenv("NUCLEUS_LOG_DIR", str(log_dir))
    binaries = [_binary(tmp_path, name) for name in ("bat", "bun", "fd")]
    binaries += [_binary(tmp_path, f"tool{index}") for index in range(6)]
    status, _calls = _run_with(
        monkeypatch,
        home,
        binaries,
        _source(tmp_path, ("_nucleus",)),
        stdout={"bat": "#compdef bat\n"},
    )
    assert status == 0

    plain = _read_lines(log_dir, _PLAIN_LOG)
    assert plain
    for index, line in enumerate(plain, start=1):
        record = activity.decode_plain(
            _PLAIN_IDENTITY,
            line,
            path=str(log_dir / _PLAIN_LOG),
            line_number=index,
        )
        assert record.integration == "completions"

    event_lines = _read_lines(log_dir, _EVENT_LOG)
    assert event_lines
    for index, line in enumerate(event_lines, start=1):
        decoded = activity.decode_line(
            _EVENT_IDENTITY,
            line,
            path=str(log_dir / _EVENT_LOG),
            line_number=index,
        )
        assert isinstance(decoded, activity.CompletionRecord)
        parsed = json.loads(line)
        assert parsed["$schema"] == "urn:nucleus:schemas:event:shell.completions:v1"

    completed = schema_support.validate_lines(
        checker, schema_support.schema_path("shell.completions.v1"), event_lines
    )
    assert completed.returncode == 0, completed.stdout + completed.stderr
