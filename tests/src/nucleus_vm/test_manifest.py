"""Tests for the ``utmctl list`` parser and the hidden running probes."""

import pytest

from nucleus.core import process, stream
from nucleus_vm import console, manifest

"""Public API of this test module (empty)."""
__all__: tuple[str, ...] = ()

"""A realistic ``utmctl list`` table with a separator row and a spaced name."""
_UTM_LIST = """UUID                                    Status    Name
--------------------------------------  --------  ---------------
E6F0D7E0-0000-0000-0000-000000000000  stopped   Android
4A0C1D2E-1111-1111-1111-111111111111  started   NixOS VM
"""

"""The logged row UTM printed with a single space after the UUID."""
_LOGGED_UTM_LIST = """UUID                                    Status    Name
--------------------------------------  --------  ---------------
E6F0D7E0-0000-0000-0000-000000000000 stopped  Android
"""


def test_parse_utm_list_reads_uuid_name_and_status() -> None:
    """Rows carry the UUID, the display name, and the raw status."""
    assert manifest.parse_utm_list(_UTM_LIST) == (
        ("E6F0D7E0-0000-0000-0000-000000000000", "Android", "stopped"),
        ("4A0C1D2E-1111-1111-1111-111111111111", "NixOS VM", "started"),
    )


def test_parse_utm_list_reads_the_logged_single_space_row() -> None:
    """A logged row with one space after the UUID still carries all columns."""
    assert manifest.parse_utm_list(_LOGGED_UTM_LIST) == (
        ("E6F0D7E0-0000-0000-0000-000000000000", "Android", "stopped"),
    )


def test_parse_utm_list_joins_every_remaining_token_into_the_name() -> None:
    """A name carrying spaces consumes every token left after the other cells."""
    text = "UUID Status Name\n--- --- ---\nE6F0 started NixOS VM\n"
    assert manifest.parse_utm_list(text) == (("E6F0", "NixOS VM", "started"),)


def test_parse_utm_list_reads_a_table_mixing_one_and_two_space_gaps() -> None:
    """Single-space and aligned rows parse the same way in one table."""
    text = (
        "UUID  Status  Name\n"
        "----  ------  ----\n"
        "E6F0  stopped  Android\n"
        "4A0C started NixOS VM\n"
    )
    assert manifest.parse_utm_list(text) == (
        ("E6F0", "Android", "stopped"),
        ("4A0C", "NixOS VM", "started"),
    )


def test_parse_utm_list_refuses_a_row_with_too_few_tokens() -> None:
    """A ragged row is refused rather than read with a shifted column."""
    text = "UUID  Status  Name\n---  ---  ---\nE6F0  stopped\n"
    with pytest.raises(console.VmError, match="expected 3 columns"):
        manifest.parse_utm_list(text)


def test_parse_utm_list_refuses_a_header_missing_name() -> None:
    """A table without the Name column cannot name its rows."""
    text = "UUID  Status\n---  ---\nE6F0  stopped\n"
    with pytest.raises(console.VmError, match="Name"):
        manifest.parse_utm_list(text)


def test_utm_running_names_reads_the_name_column() -> None:
    """Only the rows whose status is not stopped name a running guest."""
    assert manifest._utm_running_names(_UTM_LIST) == ("NixOS VM",)


def _capture(
    monkeypatch: pytest.MonkeyPatch,
) -> list[tuple[tuple[str, ...], dict[str, object]]]:
    """Record every stream call and answer with empty stdout."""
    calls: list[tuple[tuple[str, ...], dict[str, object]]] = []

    def run(argv: tuple[str, ...], **options: object) -> process.Completed:
        """Record the call and return a successful empty result."""
        calls.append((tuple(argv), dict(options)))
        return process.Completed(argv=tuple(argv), returncode=0, stdout="", stderr="")

    monkeypatch.setattr(manifest.stream, "run", run)
    return calls


def test_the_running_probes_are_hidden(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    """The tart, utmctl, and virsh probes print nothing and drop redirection."""
    calls = _capture(monkeypatch)
    monkeypatch.setattr(manifest.shutil, "which", lambda name: "/usr/bin/tart")
    utmctl = tmp_path / "utmctl"
    utmctl.write_text("#!/bin/sh\n", encoding="utf-8")
    utmctl.chmod(0o755)
    monkeypatch.setenv("UTMCTL", str(utmctl))
    assert manifest._darwin_running_ids() == ()
    assert manifest._linux_running_ids() == ()
    assert len(calls) == 3
    for _argv, options in calls:
        assert options["display"] is stream.Display.HIDDEN
        assert options["reason"] is stream.HiddenReason.PROTOCOL
        assert "out" not in options
        assert "err" not in options


def test_a_failed_utmctl_list_surfaces_its_status(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    """A non-zero utmctl listing is an error, not an empty running set."""

    def run(argv: tuple[str, ...], **_options: object) -> process.Completed:
        """Return the empty stdout utmctl leaves behind when it exits 134."""
        return process.Completed(argv=tuple(argv), returncode=134, stdout="", stderr="")

    monkeypatch.setattr(manifest.stream, "run", run)
    monkeypatch.setattr(manifest.shutil, "which", lambda name: None)
    utmctl = tmp_path / "utmctl"
    utmctl.write_text("#!/bin/sh\n", encoding="utf-8")
    utmctl.chmod(0o755)
    monkeypatch.setenv("UTMCTL", str(utmctl))
    with pytest.raises(console.VmError, match="status 134"):
        manifest._darwin_running_ids()
