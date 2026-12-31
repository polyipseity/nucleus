"""The Windows system-drive free-space adapter."""

import pytest

from nucleus.core import process, stream
from nucleus_windows import space

"""Public API of this test module (empty)."""
__all__ = ()


def test_system_drive_free_space_queries_win32_logical_disk(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The adapter reads FreeSpace from Win32_LogicalDisk for the system drive."""
    calls: list[tuple[tuple[str, ...], dict[str, object]]] = []

    def fake(argv: tuple[str, ...], **options: object) -> process.Completed:
        """Record the hidden PowerShell query and answer a byte count."""
        calls.append((argv, options))
        return process.Completed(
            argv=argv, returncode=0, stdout="20000000000\n", stderr=""
        )

    monkeypatch.setattr(space.stream, "run", fake)
    assert space.system_drive_free_bytes("C:") == 20000000000
    argv, options = calls[0]
    assert argv[:3] == (
        process.executable("powershell"),
        "-NoProfile",
        "-Command",
    )
    script = argv[3]
    assert "Get-CimInstance -ClassName Win32_LogicalDisk" in script
    assert "DeviceID='C:'" in script
    assert ".FreeSpace" in script
    assert options["display"] is stream.Display.HIDDEN
    assert options["reason"] is stream.HiddenReason.BACKGROUND
    assert options["label"] == "health"
    assert options["check"] is False


def test_check_system_drive_zero_skips_the_probe_and_emits_the_disabled_notice(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A zero threshold skips PowerShell and emits the shared health notice."""
    monkeypatch.delenv("SystemDrive", raising=False)
    monkeypatch.setattr(
        space,
        "system_drive_free_bytes",
        lambda *args, **kwargs: pytest.fail("zero threshold must not probe"),
    )
    space.check_system_drive(0)
    assert (
        "health: disk space check disabled by --min-free-bytes 0\n"
        in capsys.readouterr().out
    )


def test_check_system_drive_names_the_drive_and_bytes_below_the_floor(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A shortfall is an error naming the system drive with MiB and GiB text."""
    monkeypatch.setenv("SystemDrive", "C:")
    monkeypatch.setattr(
        space, "system_drive_free_bytes", lambda drive, **kwargs: 1_500_000_000
    )
    with pytest.raises(space.SpaceCheckError) as raised:
        space.check_system_drive(16000000000)
    message = str(raised.value)
    assert "C:" in message
    assert "MiB" in message and "GiB" in message


def test_check_system_drive_passes_when_free_meets_the_floor(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Enough free space succeeds without an error."""
    monkeypatch.setenv("SystemDrive", "C:")
    monkeypatch.setattr(
        space, "system_drive_free_bytes", lambda drive, **kwargs: 20_000_000_000
    )
    space.check_system_drive(16000000000)


def test_check_system_drive_requires_systemdrive(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An unset SystemDrive is a hard error, never a guessed drive letter."""
    monkeypatch.delenv("SystemDrive", raising=False)
    with pytest.raises(space.SpaceCheckError, match="SystemDrive"):
        space.check_system_drive(1)


@pytest.mark.parametrize("drive", ("C", "C:\\", "1:", "C:'; Remove-Item x"))
def test_invalid_system_drive_never_reaches_the_powershell_filter(
    drive: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An invalid SystemDrive fails before any PowerShell filter interpolation."""

    def fail(*args: object, **options: object) -> process.Completed:
        """Fail the test if an invalid drive ever starts a query."""
        del args, options
        raise AssertionError("invalid SystemDrive must fail before the query")

    monkeypatch.setattr(space.stream, "run", fail)
    monkeypatch.setenv("SystemDrive", drive)
    with pytest.raises(space.SpaceCheckError, match="SystemDrive"):
        space.check_system_drive(1)
    with pytest.raises(space.SpaceCheckError, match="SystemDrive"):
        space.system_drive_free_bytes(drive)


def test_system_drive_free_space_rejects_a_failed_or_non_numeric_query(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Query failure and malformed output raise instead of defaulting to zero."""
    for completed in (
        process.Completed(argv=(), returncode=1, stdout="", stderr="boom"),
        process.Completed(argv=(), returncode=0, stdout="not-a-number\n", stderr=""),
    ):
        monkeypatch.setattr(
            space.stream,
            "run",
            lambda argv, _completed=completed, **options: _completed,
        )
        with pytest.raises(space.SpaceCheckError):
            space.system_drive_free_bytes("C:")
