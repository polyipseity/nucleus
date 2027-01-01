"""Tests for the ``qemu-img`` disk probes."""

from pathlib import Path

import pytest

from nucleus.core import process, stream
from nucleus_vm import disk

"""Public API of this test module (empty)."""
__all__: tuple[str, ...] = ()


def test_the_info_probe_is_hidden(monkeypatch: pytest.MonkeyPatch) -> None:
    """The JSON metadata is machine-read, so it stays out of the console."""
    calls: list[dict[str, object]] = []

    def run(argv: tuple[str, ...], **options: object) -> process.Completed:
        """Record the probe options and answer with one metadata document."""
        calls.append(dict(options))
        return process.Completed(
            argv=tuple(argv), returncode=0, stdout='{"format": "qcow2"}', stderr=""
        )

    monkeypatch.setattr(disk.stream, "run", run)
    assert disk.read_info(Path("/tmp/disk.qcow2")) == {"format": "qcow2"}
    assert calls[0]["display"] is stream.Display.HIDDEN
    assert calls[0]["reason"] is stream.HiddenReason.PROTOCOL
    assert "out" not in calls[0]
    assert "err" not in calls[0]
