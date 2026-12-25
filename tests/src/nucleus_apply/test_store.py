"""Tests for the read-only Nix store audit."""

from pathlib import Path

import pytest

from nucleus.core import process, stream
from nucleus_apply import store

"""Public API of this test module (empty)."""
__all__ = ()


def _completed(status: int = 0, stdout: str = "") -> process.Completed:
    """Return a captured result with the given status and stdout."""
    return process.Completed(argv=(), returncode=status, stdout=stdout, stderr="")


def test_store_audit_streams_gc_and_restart_operations(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """GC-root listing and linux-builder restart actions stream live under store."""
    calls: list[tuple[tuple[str, ...], dict[str, object]]] = []

    def fake(argv: tuple[str, ...], **options: object) -> process.Completed:
        """Record the operation options and script the probe answers."""
        calls.append((argv, options))
        if argv[:2] == ("nix-store", "--gc"):
            return _completed(0, "/nix/store/root -> /nix/var/nix/profiles/system\n")
        if "print" in argv:
            return _completed(1)
        if "kickstart" in argv:
            return _completed(0)
        return _completed(1)

    monkeypatch.setattr(store.stream, "run", fake)
    store._gc_roots()
    store._builder_ready(tmp_path)
    gc_argv, gc_options = calls[0]
    assert gc_argv == ("nix-store", "--gc", "--print-roots")
    assert gc_options["display"] is stream.Display.LIVE
    assert gc_options["label"] == "store"
    assert gc_options["check"] is False
    for argv, options in calls[1:]:
        assert options["display"] is stream.Display.LIVE
        assert options["label"] == "store"
        assert options["check"] is False
    assert any("kickstart" in argv for argv, _ in calls)


def test_store_token_check_is_hidden_background(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The apply ticket probe stays hidden as background maintenance."""
    monkeypatch.setattr(store.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(store.env, "is_root", lambda: False)
    calls: list[dict[str, object]] = []

    def fake(argv: tuple[str, ...], **options: object) -> process.Completed:
        """Record the token options and answer that the ticket is valid."""
        del argv
        calls.append(options)
        return _completed(0)

    monkeypatch.setattr(store.stream, "run", fake)
    assert store._acquire_privileges() is None
    assert calls[0]["display"] is stream.Display.HIDDEN
    assert calls[0]["reason"] is stream.HiddenReason.BACKGROUND
    assert calls[0]["label"] == "store"
    assert calls[0]["check"] is False
