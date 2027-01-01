"""Tests for the in-process prek hook installer."""

from pathlib import Path

import pytest

from nucleus.core import output, process, stream
from nucleus_apply import prek
from nucleus_apply.console import ApplyError
from nucleus_logs import activity

"""Public API of this test module (empty)."""
__all__ = ()

"""The temporary log root name each test points ``NUCLEUS_LOG_DIR`` at."""
_LOG_DIR = "logs"

"""The git hook plain log identity."""
_PLAIN_IDENTITY = "shell-git-hook-installation"

"""The git hook plain log file name."""
_PLAIN_LOG = "shell-git-hook-installation.log"


@pytest.fixture(autouse=True)
def _isolated_logs(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Point the USER activity log root at the test's temporary directory."""
    monkeypatch.setenv("NUCLEUS_LOG_DIR", str(tmp_path / _LOG_DIR))


def _plain_records(tmp_path: Path) -> list[activity.PlainRecord]:
    """Decode every plain activity line written to the git hook log."""
    path = tmp_path / _LOG_DIR / _PLAIN_LOG
    if not path.exists():
        return []
    return [
        activity.decode_plain(_PLAIN_IDENTITY, line, path=str(path), line_number=index)
        for index, line in enumerate(
            path.read_text(encoding="utf-8").splitlines(), start=1
        )
    ]


def test_a_checkout_without_prek_toml_installs_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A repository that did not opt in never runs ``prek``."""
    calls: list[tuple[str, ...]] = []

    def _record(argv: tuple[str, ...], **_: object) -> process.Completed:
        """Record the argv a caller would have run."""
        calls.append(argv)
        return process.Completed(argv=argv, returncode=0, stdout="", stderr="")

    monkeypatch.setattr(prek.stream, "run", _record)
    prek.install_hooks(tmp_path)
    assert calls == []


def test_a_missing_prek_warns_and_skips(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """An opted-in checkout without ``prek`` warns rather than failing the apply."""
    (tmp_path / "prek.toml").write_text("")
    monkeypatch.setattr(prek.shutil, "which", lambda _name: None)
    prek.install_hooks(tmp_path)
    captured = capsys.readouterr()
    message = f"prek binary not found; skipping hook installation for {tmp_path}"
    assert captured.out == ""
    assert captured.err == f"git hook installation: warning: {message}\n"
    plain = _plain_records(tmp_path)
    assert [(record.level, record.message) for record in plain] == [
        ("warning", message)
    ]
    for name in ("NO_COLOR", "CLICOLOR_FORCE", "TERM"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("FORCE_COLOR", "1")
    prek.install_hooks(tmp_path)
    bold = capsys.readouterr()
    expected = output.format_message(
        "git hook installation",
        message,
        level=output.Level.WARNING,
        paint=output.palette(),
    )
    assert expected.startswith("\x1b[1mgit hook installation\x1b[0m: ")
    assert bold.err == f"{expected}\n"
    assert "nucleus:" not in bold.err


def test_a_failing_prek_install_is_an_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A checkout that opted in must not lose its hooks silently."""
    (tmp_path / "prek.toml").write_text("")
    monkeypatch.setattr(prek.shutil, "which", lambda _name: "/usr/bin/prek")

    def _fail(argv: tuple[str, ...], **_: object) -> process.Completed:
        """Answer the status a failing ``prek install`` reports."""
        return process.Completed(argv=argv, returncode=3, stdout="", stderr="")

    monkeypatch.setattr(prek.stream, "run", _fail)
    with pytest.raises(ApplyError):
        prek.install_hooks(tmp_path)
    captured = capsys.readouterr()
    message = f"failed to install hooks in {tmp_path}"
    assert captured.out == ""
    assert captured.err == f"git hook installation: error: {message}\n"
    plain = _plain_records(tmp_path)
    assert [(record.level, record.message) for record in plain] == [("error", message)]


def test_the_install_runs_in_the_checkout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``prek install --quiet`` runs with the checkout as its working directory."""
    (tmp_path / "prek.toml").write_text("")
    monkeypatch.setattr(prek.shutil, "which", lambda _name: "/usr/bin/prek")
    seen: list[tuple[tuple[str, ...], Path | None]] = []

    def _record(argv: tuple[str, ...], **kwargs: object) -> process.Completed:
        """Record the argv and working directory one run would use."""
        cwd = kwargs.get("cwd")
        seen.append((argv, cwd if isinstance(cwd, Path) else None))
        return process.Completed(argv=argv, returncode=0, stdout="", stderr="")

    monkeypatch.setattr(prek.stream, "run", _record)
    prek.install_hooks(tmp_path)
    assert seen == [(("/usr/bin/prek", "install", "--quiet"), tmp_path)]


def test_prek_install_is_visible(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The hook installer streams live under the git-hook-installation label."""
    (tmp_path / "prek.toml").write_text("", encoding="utf-8")
    monkeypatch.setattr(prek.shutil, "which", lambda _name: "/usr/bin/prek")
    calls: list[dict[str, object]] = []

    def fake(argv: tuple[str, ...], **options: object) -> process.Completed:
        """Record the install options and answer success."""
        del argv
        calls.append(options)
        return process.Completed(argv=(), returncode=0, stdout="", stderr="")

    monkeypatch.setattr(prek.stream, "run", fake)
    prek.install_hooks(tmp_path)
    assert calls[0]["display"] is stream.Display.LIVE
    assert calls[0]["label"] == "git hook installation"
    assert calls[0]["cwd"] == tmp_path
    assert calls[0]["check"] is False
