"""Tests for the guest credential owner probe."""

import pytest

from nucleus.core import process, stream
from nucleus_vm import credentials

"""Public API of this test module (empty)."""
__all__: tuple[str, ...] = ()


def test_the_owner_probe_is_hidden(monkeypatch: pytest.MonkeyPatch) -> None:
    """The login name lookup is machine-read, so it stays out of the console."""
    monkeypatch.delenv(credentials._OWNER_ENV, raising=False)
    monkeypatch.delenv("USER", raising=False)
    monkeypatch.setattr(credentials.shutil, "which", lambda name: "/usr/bin/id")
    calls: list[dict[str, object]] = []

    def run(argv: tuple[str, ...], **options: object) -> process.Completed:
        """Record the probe options and answer with the login name."""
        calls.append(dict(options))
        return process.Completed(
            argv=tuple(argv), returncode=0, stdout="owner\n", stderr=""
        )

    monkeypatch.setattr(credentials.stream, "run", run)
    assert credentials._owner() == "owner"
    assert calls[0]["display"] is stream.Display.HIDDEN
    assert calls[0]["reason"] is stream.HiddenReason.PROTOCOL
    assert "out" not in calls[0]
    assert "err" not in calls[0]
