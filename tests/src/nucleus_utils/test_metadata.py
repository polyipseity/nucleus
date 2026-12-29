"""Behaviour of ``nucleus utils strip-metadata``: the per-format tool choice and the report."""

import os
import shlex
import sys
import threading
import time
from pathlib import Path

import pytest

from nucleus import Invocation
from nucleus_utils import dialogs, main, metadata

"""Public API of this test module (empty)."""
__all__ = ()

"""The stub toolchain is a POSIX shell script, so Windows skips the suite."""
pytestmark = pytest.mark.skipif(
    sys.platform == "win32", reason="the tool stubs are POSIX shell scripts"
)


def _invoke(*args: str) -> int:
    """Run one ``nucleus utils`` invocation in-process."""
    return main(Invocation("utils", args, frozenset(), {}))


def _exit_stub(
    bin_dir: Path, name: str, log: Path, status: int, message: str = ""
) -> None:
    """Write a ``name`` stand-in that records its argv and exits with ``status``."""
    path = bin_dir / name
    diagnostic = f"printf '%s\\n' {shlex.quote(message)} >&2\n" if message else ""
    path.write_text(
        "#!/bin/sh\n"
        f"printf '%s\\n' \"{name} $*\" >>{shlex.quote(str(log))}\n"
        f"{diagnostic}"
        f"exit {status}\n",
        encoding="utf-8",
    )
    path.chmod(0o755)


class _Recorder:
    """Capture the dialogs and notifications the command asks for."""

    def __init__(self) -> None:
        """Start with no recorded feedback."""
        self.dialogs: list[str] = []
        self.notifications: list[str] = []


def _prepare(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    exiftool_status: int = 0,
    exiftool_message: str = "",
) -> tuple[Path, Path, Path, _Recorder]:
    """Install the tool stubs, isolate ``PATH``, and capture feedback."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    tool_log = tmp_path / "tools.log"
    _exit_stub(bin_dir, "mat2", tool_log, 0)
    _exit_stub(bin_dir, "exiftool", tool_log, exiftool_status, message=exiftool_message)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    recorder = _Recorder()
    monkeypatch.setattr(
        metadata, "notify", lambda title, body: recorder.notifications.append(body)
    )
    monkeypatch.setattr(
        metadata, "popup", lambda title, body: recorder.dialogs.append(body)
    )
    return bin_dir, tool_log, tmp_path / "work", recorder


def _file(path: Path) -> Path:
    """Create one input file with distinguishable content."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("fixture\n", encoding="utf-8")
    return path


def _bullets(body: str) -> int:
    """Count the list entries one dialog body carries."""
    return body.count("• ")


def test_a_mixed_selection_reports_every_skip_in_one_dialog(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """One dialog lists the skipped inputs, omits processed ones, and reports the counts."""
    _, _, work, recorder = _prepare(tmp_path, monkeypatch)
    one = _file(work / "one.pdf")
    two = _file(work / "two.pdf")
    docx = _file(work / "report.docx")

    assert _invoke("strip-metadata", "--dialog", str(one), str(two), str(docx)) == 0

    assert len(recorder.dialogs) == 1
    body = recorder.dialogs[0]
    assert "one.pdf" in body and "two.pdf" in body
    assert "report.docx" not in body
    assert "Stripped metadata from 1 of 3 file(s)." in body
    assert "Not processed (2):" in body
    assert capsys.readouterr().err.count("warning:") == 2


def test_the_dialog_body_travels_as_argv_not_as_script_source() -> None:
    """A path with a quote and a backslash stays in the argv body, never the AppleScript text."""
    weird = 'we"ird\\one.pdf'
    argv = dialogs._popup_argv("strip metadata", weird)
    if argv is None:
        pytest.skip("no dialog tool on this host")
    assert argv[-1] == weird
    assert weird not in "".join(argv[:-1])


def test_the_report_is_capped_with_a_count_of_the_remainder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Twelve skipped inputs list ten bullets and summarize the other two."""
    _, _, work, recorder = _prepare(tmp_path, monkeypatch)
    files = [_file(work / f"input{index}.pdf") for index in range(1, 13)]

    assert _invoke("strip-metadata", "--dialog", *(str(path) for path in files)) == 0

    body = recorder.dialogs[0]
    assert _bullets(body) == 10
    assert "... and 2 more." in body
    assert capsys.readouterr().err.count("warning:") == 12


def test_nothing_skipped_shows_no_dialog(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A fully processed selection sends no dialog but still posts a success notification."""
    _, tool_log, work, recorder = _prepare(tmp_path, monkeypatch)
    docx = _file(work / "report.docx")

    assert _invoke("strip-metadata", "--dialog", str(docx)) == 0

    assert recorder.dialogs == []
    assert recorder.notifications == [f"Stripped metadata: {docx}"]
    assert tool_log.read_text(encoding="utf-8").splitlines() == [
        f"mat2 --inplace --unknown-members keep {docx}"
    ]
    captured = capsys.readouterr()
    assert captured.err == ""
    assert f"stripped metadata: {docx}\n" in captured.out


def test_without_dialog_each_skip_is_notified_and_no_dialog_appears(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The terminal path posts one notification per skipped input and never a dialog."""
    _, _, work, recorder = _prepare(tmp_path, monkeypatch)
    pdf = _file(work / "one.pdf")

    assert _invoke("strip-metadata", str(pdf)) == 0

    assert recorder.dialogs == []
    assert recorder.notifications == [f"Skipped PDF (not supported): {pdf}"]
    assert capsys.readouterr().err.count("warning:") == 1


def test_a_failing_input_does_not_abandon_the_remaining_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A tool failure exits non-zero, restores the original, and still reports later inputs."""
    _, _, work, recorder = _prepare(tmp_path, monkeypatch, exiftool_status=1)
    broken = _file(work / "broken.jpg")
    pdf = _file(work / "one.pdf")

    assert _invoke("strip-metadata", "--dialog", str(broken), str(pdf)) == 1

    body = recorder.dialogs[0]
    assert "broken.jpg" in body
    assert "one.pdf" in body
    assert broken.read_text(encoding="utf-8") == "fixture\n"
    assert not Path(f"{broken}.bak").exists()
    assert capsys.readouterr().err.count("error:") == 1


def test_a_failing_tool_explains_itself_on_stderr(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A non-zero strip prints the tool's own message and restores the original."""
    _prepare(
        tmp_path,
        monkeypatch,
        exiftool_status=1,
        exiftool_message="Error: File format error",
    )
    image = _file(tmp_path / "work" / "broken.jpg")

    assert _invoke("strip-metadata", str(image)) == 1

    captured = capsys.readouterr()
    assert "Error: File format error" in captured.err
    assert "metadata stripping failed, restored original" in captured.err
    assert image.read_text(encoding="utf-8") == "fixture\n"
    assert not Path(f"{image}.bak").exists()


def test_a_refused_input_is_reported_instead_of_silently_skipped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """An existing ``.bak`` exits non-zero, appears in the dialog, and reports an error."""
    _, _, work, recorder = _prepare(tmp_path, monkeypatch)
    docx = _file(work / "report.docx")
    Path(f"{docx}.bak").write_text("older-backup\n", encoding="utf-8")

    assert _invoke("strip-metadata", "--dialog", str(docx)) == 1

    assert len(recorder.dialogs) == 1
    assert ".bak backup already exists" in recorder.dialogs[0]
    assert "backup already exists, refusing to overwrite" in capsys.readouterr().err


def test_rm_bak_removes_the_backup_after_success(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """``--rm-bak`` deletes the backup once the strip succeeded."""
    _, _, work, _ = _prepare(tmp_path, monkeypatch)
    docx = _file(work / "report.docx")

    assert _invoke("strip-metadata", "--rm-bak", str(docx)) == 0

    assert not Path(f"{docx}.bak").exists()
    captured = capsys.readouterr()
    assert captured.err == ""
    assert f"stripped metadata: {docx}\n" in captured.out


def test_exiftool_keeps_the_icc_profile(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The in-place strip passes ``--icc_profile:all`` so colour rendering survives."""
    _, tool_log, work, _ = _prepare(tmp_path, monkeypatch)
    image = _file(work / "photo.jpg")

    assert _invoke("strip-metadata", str(image)) == 0

    assert tool_log.read_text(encoding="utf-8").splitlines() == [
        f"exiftool -all= --icc_profile:all -overwrite_original {image}"
    ]
    captured = capsys.readouterr()
    assert captured.err == ""
    assert f"stripped metadata: {image}\n" in captured.out


def test_an_unknown_option_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """An unrecognized flag exits non-zero and is named in the warning."""
    _prepare(tmp_path, monkeypatch)

    assert _invoke("strip-metadata", "--bogus") == 2

    assert "unknown option '--bogus'" in capsys.readouterr().err


def test_the_usage_line_names_the_command(capsys: pytest.CaptureFixture[str]) -> None:
    """``--help`` exits 0 and the first line names ``nucleus utils``."""
    assert _invoke("--help") == 0

    captured = capsys.readouterr()
    assert captured.out.splitlines()[0].startswith("usage: nucleus utils ")
    assert captured.err == ""


def test_metadata_streams_convert_waits(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The wait on mat2 streams its output before it exits."""
    bin_dir, _, work, _ = _prepare(tmp_path, monkeypatch)
    ready = tmp_path / "mat2.ready"
    gate = tmp_path / "mat2.gate"
    mat2 = bin_dir / "mat2"
    mat2.write_text(
        "#!/bin/sh\n"
        "printf 'mat2-start\\n'\n"
        f"printf 'ready\\n' >{shlex.quote(str(ready))}\n"
        f"while [ ! -f {shlex.quote(str(gate))} ]; do sleep 0.02; done\n"
        "printf 'mat2-end\\n' >&2\n"
        "exit 0\n",
        encoding="utf-8",
    )
    mat2.chmod(0o755)
    document = _file(work / "report.docx")
    result: list[int] = []

    def invoke() -> None:
        """Run the strip command on the document and record its status."""
        result.append(_invoke("strip-metadata", str(document)))

    thread = threading.Thread(target=invoke, daemon=True)
    thread.start()
    stdout, stderr = "", ""
    try:
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            captured = capsys.readouterr()
            stdout += captured.out
            stderr += captured.err
            if ready.exists() and "strip-metadata: mat2-start" in stdout:
                break
            time.sleep(0.02)
        assert thread.is_alive(), (
            "the conversion returned before the child was released"
        )
        assert "strip-metadata: running" not in stderr
        assert "strip-metadata: mat2-start" in stdout
        assert "strip-metadata: mat2-end" not in stderr
    finally:
        gate.write_text("release\n", encoding="utf-8")
        thread.join(timeout=10)
    captured = capsys.readouterr()
    stdout += captured.out
    stderr += captured.err
    assert not thread.is_alive()
    assert result == [0]
    assert "strip-metadata: mat2-end" in stderr
    assert "strip-metadata: running" not in stderr
