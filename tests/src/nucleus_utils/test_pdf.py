"""Behaviour of ``nucleus utils optimize-pdf``: the Ghostscript argv and the backup lifecycle."""

import os
import shlex
import sys
import threading
import time
from pathlib import Path

import pytest

from nucleus import Invocation
from nucleus_utils import main

"""Public API of this test module (empty)."""
__all__ = ()

"""The stub toolchain is a POSIX shell script, so Windows skips the suite."""
pytestmark = pytest.mark.skipif(
    sys.platform == "win32", reason="the Ghostscript stub is a POSIX shell script"
)

"""The Ghostscript presets the command documents, in documented order."""
_PRESETS = ("default", "ebook", "prepress", "printer", "screen")


def _invoke(*args: str) -> int:
    """Run one ``nucleus utils`` invocation in-process."""
    return main(Invocation("utils", args, frozenset(), {}))


def _prepare(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> tuple[Path, Path]:
    """Create the stub bin directory, put it first on ``PATH``, and isolate ``TMPDIR``."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    log = tmp_path / "gs.argv"
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("TMPDIR", str(tmp_path / "tmp"))
    return bin_dir, log


def _ghostscript_stub(
    path: Path, log: Path, status: int, payload: str, message: str = ""
) -> None:
    """Write a ``gs`` stand-in that records its argv and writes ``payload`` to its output."""
    diagnostic = f"printf '%s\\n' {shlex.quote(message)} >&2\n" if message else ""
    path.write_text(
        "#!/bin/sh\n"
        f"printf '%s\\n' \"$0 $*\" >>{shlex.quote(str(log))}\n"
        'for _arg in "$@"; do\n'
        '  case "$_arg" in\n'
        "  -sOutputFile=*)\n"
        f"    printf '%s\\n' {shlex.quote(payload)} >\"${{_arg#-sOutputFile=}}\"\n"
        "    ;;\n"
        "  esac\n"
        "done\n"
        f"{diagnostic}"
        f"exit {status}\n",
        encoding="utf-8",
    )
    path.chmod(0o755)


def _recorded(log: Path) -> list[str]:
    """Return the recorded Ghostscript invocations, empty when it never ran."""
    return log.read_text(encoding="utf-8").splitlines() if log.is_file() else []


def _fixture(tmp_path: Path) -> Path:
    """Create one input PDF with distinguishable content."""
    pdf = tmp_path / "input.pdf"
    pdf.write_text("original-bytes\n", encoding="utf-8")
    return pdf


def test_default_preset_runs_ghostscript_once_with_the_documented_argv(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The default preset runs one gs invocation with the whole flag set, in order."""
    bin_dir, log = _prepare(monkeypatch, tmp_path)
    gs = bin_dir / "gs"
    _ghostscript_stub(gs, log, 0, "optimized-by-stub")
    pdf = _fixture(tmp_path)

    assert _invoke("optimize-pdf", str(pdf)) == 0

    assert _recorded(log) == [
        (
            f"{gs} -sDEVICE=pdfwrite -dCompatibilityLevel=2.0 "
            f"-dPDFSETTINGS=/default -dNOPAUSE -dQUIET -dBATCH "
            f"-sOutputFile={pdf} {pdf}.bak"
        )
    ]
    captured = capsys.readouterr()
    assert captured.err == ""
    assert captured.out.endswith(f"optimized: {pdf} (preset: default)\n")


@pytest.mark.parametrize("preset", _PRESETS)
def test_every_documented_preset_reaches_ghostscript_as_one_argv_word(
    preset: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Each preset lands in argv as one ``-dPDFSETTINGS=/<preset>`` word."""
    bin_dir, log = _prepare(monkeypatch, tmp_path)
    _ghostscript_stub(bin_dir / "gs", log, 0, "optimized-by-stub")
    pdf = _fixture(tmp_path)

    assert _invoke("optimize-pdf", "--preset", preset, str(pdf)) == 0

    words = _recorded(log)[0].split(" ")
    assert f"-dPDFSETTINGS=/{preset}" in words
    captured = capsys.readouterr()
    assert captured.err == ""
    assert captured.out.endswith(f"optimized: {pdf} (preset: {preset})\n")


def test_each_input_produces_its_own_invocation_and_output(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Two inputs get two invocations and each receives the Ghostscript output."""
    bin_dir, log = _prepare(monkeypatch, tmp_path)
    _ghostscript_stub(bin_dir / "gs", log, 0, "optimized-by-stub")
    first = tmp_path / "first.pdf"
    second = tmp_path / "second.pdf"
    first.write_text("original-bytes\n", encoding="utf-8")
    second.write_text("original-bytes\n", encoding="utf-8")

    assert _invoke("optimize-pdf", str(first), str(second)) == 0

    assert len(_recorded(log)) == 2
    assert first.read_text(encoding="utf-8") == "optimized-by-stub\n"
    assert second.read_text(encoding="utf-8") == "optimized-by-stub\n"
    captured = capsys.readouterr()
    assert captured.err == ""
    assert captured.out.count("optimized: ") == 2


def test_the_original_is_kept_as_backup_after_a_successful_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The optimized bytes land at the input path and the original survives as ``.bak``."""
    bin_dir, log = _prepare(monkeypatch, tmp_path)
    _ghostscript_stub(bin_dir / "gs", log, 0, "optimized-by-stub")
    pdf = _fixture(tmp_path)

    assert _invoke("optimize-pdf", str(pdf)) == 0

    assert pdf.read_text(encoding="utf-8") == "optimized-by-stub\n"
    assert Path(f"{pdf}.bak").read_text(encoding="utf-8") == "original-bytes\n"
    assert capsys.readouterr().out.endswith(f"optimized: {pdf} (preset: default)\n")


def test_rm_bak_removes_the_backup_after_success(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """``--rm-bak`` removes the backup but still writes the optimized output."""
    bin_dir, log = _prepare(monkeypatch, tmp_path)
    _ghostscript_stub(bin_dir / "gs", log, 0, "optimized-by-stub")
    pdf = _fixture(tmp_path)

    assert _invoke("optimize-pdf", "--rm-bak", str(pdf)) == 0

    assert not Path(f"{pdf}.bak").exists()
    assert pdf.read_text(encoding="utf-8") == "optimized-by-stub\n"
    captured = capsys.readouterr()
    assert captured.err == ""
    assert captured.out.endswith(f"optimized: {pdf} (preset: default)\n")


def test_an_unknown_preset_fails_before_ghostscript_runs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A refused preset leaves the input untouched and is reported to the user."""
    bin_dir, log = _prepare(monkeypatch, tmp_path)
    _ghostscript_stub(bin_dir / "gs", log, 0, "optimized-by-stub")
    pdf = _fixture(tmp_path)

    assert _invoke("optimize-pdf", "--preset", "bogus", str(pdf)) == 2

    captured = capsys.readouterr()
    assert _recorded(log) == []
    assert not Path(f"{pdf}.bak").exists()
    assert pdf.read_text(encoding="utf-8") == "original-bytes\n"
    assert "must be one of: default, ebook, prepress, printer, screen" in captured.err


def test_a_failing_ghostscript_restores_the_original_and_leaves_no_backup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A non-zero gs run restores the original bytes and reports one error line."""
    bin_dir, log = _prepare(monkeypatch, tmp_path)
    _ghostscript_stub(bin_dir / "gs", log, 7, "half-written-by-failed-stub")
    pdf = _fixture(tmp_path)

    assert _invoke("optimize-pdf", str(pdf)) == 1

    captured = capsys.readouterr()
    assert len(_recorded(log)) == 1
    assert not Path(f"{pdf}.bak").exists()
    assert pdf.read_text(encoding="utf-8") == "original-bytes\n"
    assert captured.err.count("error:") == 1
    assert "optimization failed, restored original" in captured.err


def test_a_failing_ghostscript_explains_itself_on_stderr(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A non-zero gs run prints the tool's own message and restores the original."""
    bin_dir, log = _prepare(monkeypatch, tmp_path)
    _ghostscript_stub(
        bin_dir / "gs",
        log,
        7,
        "half-written-by-failed-stub",
        message="gs: cannot open the input file",
    )
    pdf = _fixture(tmp_path)

    assert _invoke("optimize-pdf", str(pdf)) == 1

    captured = capsys.readouterr()
    assert "gs: cannot open the input file" in captured.err
    assert "optimization failed, restored original" in captured.err
    assert pdf.read_text(encoding="utf-8") == "original-bytes\n"
    assert not Path(f"{pdf}.bak").exists()


def test_an_empty_file_list_is_refused_before_ghostscript_runs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """An empty selection exits non-zero and never invokes Ghostscript."""
    bin_dir, log = _prepare(monkeypatch, tmp_path)
    _ghostscript_stub(bin_dir / "gs", log, 0, "optimized-by-stub")

    assert _invoke("optimize-pdf") == 2

    assert _recorded(log) == []
    assert "missing required argument 'file'" in capsys.readouterr().err


def test_a_non_file_is_skipped_with_a_warning(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A missing path is warned about and does not stop the remaining input."""
    bin_dir, log = _prepare(monkeypatch, tmp_path)
    _ghostscript_stub(bin_dir / "gs", log, 0, "optimized-by-stub")
    pdf = _fixture(tmp_path)
    missing = tmp_path / "missing.pdf"

    assert _invoke("optimize-pdf", str(missing), str(pdf)) == 0

    captured = capsys.readouterr()
    assert len(_recorded(log)) == 1
    assert f"skipping non-file: {missing}" in captured.err


def test_an_existing_backup_refuses_the_input_before_ghostscript_runs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """An existing ``.bak`` is a hard error so a prior original can never be overwritten."""
    bin_dir, log = _prepare(monkeypatch, tmp_path)
    _ghostscript_stub(bin_dir / "gs", log, 0, "optimized-by-stub")
    pdf = _fixture(tmp_path)
    Path(f"{pdf}.bak").write_text("older-backup\n", encoding="utf-8")

    assert _invoke("optimize-pdf", str(pdf)) == 1

    captured = capsys.readouterr()
    assert _recorded(log) == []
    assert pdf.read_text(encoding="utf-8") == "original-bytes\n"
    assert "backup already exists, refusing to overwrite" in captured.err


def test_pdf_only_omits_an_input_the_mime_probe_does_not_call_pdf(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``--pdf-only`` hands Ghostscript only the inputs whose MIME type is a PDF."""
    bin_dir, log = _prepare(monkeypatch, tmp_path)
    _ghostscript_stub(bin_dir / "gs", log, 0, "optimized-by-stub")
    probe = bin_dir / "file"
    probe.write_text(
        "#!/bin/sh\n"
        'case "$3" in\n'
        '*.pdf) printf "%s\\n" "application/pdf" ;;\n'
        '*) printf "%s\\n" "text/plain" ;;\n'
        "esac\n",
        encoding="utf-8",
    )
    probe.chmod(0o755)
    pdf = _fixture(tmp_path)
    text = tmp_path / "notes.txt"
    text.write_text("not a PDF\n", encoding="utf-8")

    assert _invoke("optimize-pdf", "--pdf-only", str(pdf), str(text)) == 0

    recorded = _recorded(log)
    assert len(recorded) == 1
    assert str(pdf) in recorded[0]
    assert str(text) not in recorded[0]


def test_pdf_streams_render_before_exit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The wait on Ghostscript streams both channels before exit."""
    bin_dir, _ = _prepare(monkeypatch, tmp_path)
    ready = tmp_path / "gs.ready"
    gate = tmp_path / "gs.gate"
    gs = bin_dir / "gs"
    gs.write_text(
        "#!/bin/sh\n"
        "printf 'gs-start\\n'\n"
        f"printf 'ready\\n' >{shlex.quote(str(ready))}\n"
        f"while [ ! -f {shlex.quote(str(gate))} ]; do sleep 0.02; done\n"
        'for _arg in "$@"; do\n'
        '  case "$_arg" in\n'
        "  -sOutputFile=*)\n"
        "    printf '%s\\n' 'optimized-by-stub' >\"${_arg#-sOutputFile=}\"\n"
        "    ;;\n"
        "  esac\n"
        "done\n"
        "printf 'gs-end\\n' >&2\n"
        "exit 0\n",
        encoding="utf-8",
    )
    gs.chmod(0o755)
    pdf = _fixture(tmp_path)
    result: list[int] = []

    def invoke() -> None:
        """Run the optimize command on the PDF and record its status."""
        result.append(_invoke("optimize-pdf", str(pdf)))

    thread = threading.Thread(target=invoke, daemon=True)
    thread.start()
    stdout, stderr = "", ""
    try:
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            captured = capsys.readouterr()
            stdout += captured.out
            stderr += captured.err
            if ready.exists() and "optimize-pdf: gs-start" in stdout:
                break
            time.sleep(0.02)
        assert thread.is_alive(), "the render returned before the child was released"
        assert "optimize-pdf: running" not in stderr
        assert stderr == ""
        assert "optimize-pdf: gs-start" in stdout
        assert "optimize-pdf: gs-end" not in stderr
    finally:
        gate.write_text("release\n", encoding="utf-8")
        thread.join(timeout=10)
    captured = capsys.readouterr()
    stdout += captured.out
    stderr += captured.err
    assert not thread.is_alive()
    assert result == [0]
    assert "optimize-pdf: gs-end" in stderr
    assert "optimize-pdf: running" not in stderr
    assert pdf.read_text(encoding="utf-8") == "optimized-by-stub\n"
