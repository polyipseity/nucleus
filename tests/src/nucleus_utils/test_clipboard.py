"""Behaviour of ``copy-to-clipboard``: the backend order and the override."""

import pytest

from nucleus_utils import clipboard
from tests.src.nucleus_utils.support import invoke_utils

"""Public API of this test module (empty)."""
__all__ = ()


def test_the_override_names_a_backend_outright() -> None:
    """A test or a caller that knows the backend does not need detection."""
    assert clipboard.backend({"NUCLEUS_CLIPBOARD_BACKEND": "pbcopy"}) == ("pbcopy",)


def test_the_xclip_override_carries_its_selection() -> None:
    """The selection is part of the backend, not a caller's concern."""
    assert clipboard.backend(
        {"NUCLEUS_CLIPBOARD_BACKEND": "xclip -selection clipboard"}
    ) == (
        "xclip",
        "-selection",
        "clipboard",
    )


def test_an_unknown_override_is_an_error() -> None:
    """A named backend this list does not know must not fall back to another."""
    with pytest.raises(clipboard.ClipboardError, match="clipboard backend unavailable"):
        clipboard.backend({"NUCLEUS_CLIPBOARD_BACKEND": "telepathy"})


def test_the_first_available_backend_wins(monkeypatch: pytest.MonkeyPatch) -> None:
    """Order is the policy: pbcopy before clip.exe before the Linux pair."""
    monkeypatch.setattr(
        clipboard.shutil,
        "which",
        lambda name: None if name == "pbcopy" else f"/usr/bin/{name}",
    )
    assert clipboard.backend({}) == ("clip.exe",)


def test_no_backend_is_a_named_error(monkeypatch: pytest.MonkeyPatch) -> None:
    """A host with no clipboard says which backends it tried."""
    monkeypatch.setattr(clipboard.shutil, "which", lambda _name: None)
    with pytest.raises(clipboard.ClipboardError, match="pbcopy, clip.exe, wl-copy"):
        clipboard.backend({})


def test_copy_pipes_the_text_to_the_backend(monkeypatch: pytest.MonkeyPatch) -> None:
    """The text goes in on stdin, the way every backend wants it."""
    seen: list[tuple[str, ...]] = []

    class Completed:
        """A backend that accepted the text."""

        returncode = 0
        stderr = ""

    def run(argv: tuple[str, ...], **_kwargs: object) -> Completed:
        """Record the backend invocation."""
        seen.append(tuple(argv))
        return Completed()

    monkeypatch.setattr(clipboard.stream, "run", run)
    clipboard.copy("hello", environ={"NUCLEUS_CLIPBOARD_BACKEND": "pbcopy"})
    assert seen == [("pbcopy",)]


def test_a_failing_backend_is_named(monkeypatch: pytest.MonkeyPatch) -> None:
    """A backend that exits non-zero is an error, not a silent skip."""

    class Completed:
        """A backend that refused."""

        returncode = 1
        stderr = "no display"

    monkeypatch.setattr(clipboard.stream, "run", lambda *_a, **_k: Completed())
    with pytest.raises(clipboard.ClipboardError, match="pbcopy.*no display"):
        clipboard.copy("hi", environ={"NUCLEUS_CLIPBOARD_BACKEND": "pbcopy"})


def test_run_reports_a_missing_backend_and_returns_one(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The command's exit code is the only thing a caller can branch on."""
    monkeypatch.setattr(clipboard.shutil, "which", lambda _name: None)
    monkeypatch.setattr(
        clipboard.sys,
        "stdin",
        type("Stdin", (), {"read": staticmethod(lambda: "text")})(),
    )

    assert invoke_utils(clipboard, ()) == 1
    err = capsys.readouterr().err
    assert err.startswith("nucleus utils copy-to-clipboard: error: ")
    assert "no clipboard backend available" in err
