"""Behaviour of the macOS input-source hotkey step: probes stay hidden."""

from pathlib import Path

import pytest

from nucleus.core import process
from nucleus_macos import _support, input_config

"""Public API of this test module (empty)."""
__all__ = ()

"""A minimal plist body the export probe can answer with."""
_PLIST = (
    '<?xml version="1.0" encoding="UTF-8"?>\n<plist version="1.0"><dict/></plist>\n'
)


def _completed(
    argv: tuple[str, ...], returncode: int = 0, stdout: str = ""
) -> process.Completed:
    """Return one canned child result."""
    return process.Completed(argv, returncode, stdout, "")


def test_the_defaults_export_probe_is_captured(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The full symbolichotkeys plist dump never streams to the log."""
    monkeypatch.delenv("NUCLEUS_HOTKEY_PLIST", raising=False)
    captured: list[tuple[str, ...]] = []

    def fake_capture(
        argv: tuple[str, ...], *, label: str | None = None
    ) -> process.Completed:
        """Record one captured probe and answer a plist."""
        del label
        captured.append(tuple(argv))
        return _completed(tuple(argv), 0, _PLIST)

    def fake_run(argv: tuple[str, ...], **_: object) -> process.Completed:
        """Refuse a streamed probe."""
        raise AssertionError(f"probe must be captured, not streamed: {argv}")

    monkeypatch.setattr(_support, "capture", fake_capture)
    monkeypatch.setattr(_support, "run", fake_run)

    plist = input_config._plist("60", tmp_path)

    assert captured == [(_support.DEFAULTS, "export", "com.apple.symbolichotkeys", "-")]
    assert plist.read_text(encoding="utf-8") == _PLIST


def test_the_default_value_probe_is_captured(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Building the default value uses the hidden plutil extract."""
    captured: list[tuple[str, ...]] = []

    def fake_capture(
        argv: tuple[str, ...], *, label: str | None = None
    ) -> process.Completed:
        """Record one captured probe and answer success."""
        del label
        captured.append(tuple(argv))
        return _completed(tuple(argv), 0)

    def fake_run(argv: tuple[str, ...], **_: object) -> process.Completed:
        """Refuse a streamed probe."""
        raise AssertionError(f"probe must be captured, not streamed: {argv}")

    monkeypatch.setattr(_support, "capture", fake_capture)
    monkeypatch.setattr(_support, "run", fake_run)

    value_plist = input_config._value_plist("60", input_config._HOTKEYS[0][1], tmp_path)

    assert value_plist == tmp_path / "value-60.plist"
    assert captured[0][:4] == (_support.PLUTIL, "-extract", "value", "xml1")


def test_the_entry_probe_is_captured_and_plutil_writes_stay_live(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The key extract is hidden while the required plutil mutations stream."""
    value_plist = tmp_path / "value-60.plist"
    value_plist.write_text(
        "<dict><key>type</key><string>standard</string></dict>\n", encoding="utf-8"
    )
    captured: list[tuple[str, ...]] = []
    live: list[tuple[tuple[str, ...], dict[str, object]]] = []

    def fake_capture(
        argv: tuple[str, ...], *, label: str | None = None
    ) -> process.Completed:
        """Record one captured probe and report the key missing."""
        del label
        captured.append(tuple(argv))
        return _completed(tuple(argv), 1)

    def fake_run(argv: tuple[str, ...], **options: object) -> process.Completed:
        """Record one live mutation and answer success."""
        live.append((tuple(argv), options))
        return _completed(tuple(argv), 0)

    monkeypatch.setattr(_support, "capture", fake_capture)
    monkeypatch.setattr(_support, "run", fake_run)

    entry = input_config._entry("60", tmp_path / "full.plist", value_plist, tmp_path)

    assert entry == tmp_path / "entry-60.plist"
    assert captured == [
        (
            _support.PLUTIL,
            "-extract",
            "AppleSymbolicHotKeys.60",
            "xml1",
            "-o",
            str(entry),
            str(tmp_path / "full.plist"),
        )
    ]
    assert [argv[:2] for argv, _ in live] == [
        (_support.PLUTIL, "-create"),
        (_support.PLUTIL, "-insert"),
        (_support.PLUTIL, "-insert"),
    ]
