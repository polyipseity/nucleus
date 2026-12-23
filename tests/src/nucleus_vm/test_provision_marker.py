"""Tests for the provision marker."""

from pathlib import Path

import pytest

from nucleus.core.jsonio import JSON
from nucleus_vm import manifest, provision_marker
from nucleus_vm.credentials import Credentials
from nucleus_vm.options import Options

"""Public API of this module."""
__all__ = ()

"""One manifest document shaped like the real ``VMs.json`` entries."""
_DOCUMENT: dict[str, JSON] = {
    "enabled": True,
    "type": "NixOS",
    "hostname": "Guest",
    "macAddressPrefix": "52",
    "portForwards": [{"guestPort": 22, "hostPort": 22001}],
}


def _credentials() -> Credentials:
    """Return a fixture credential set."""
    return Credentials(
        owner="owner", username="user", password="secret", ssh_public_key=None
    )


def _vm(**overrides: JSON) -> manifest.Vm:
    """Return a manifest entry, with ``overrides`` merged into its document."""
    return manifest.Vm(id="Guest", type="NixOS", document={**_DOCUMENT, **overrides})


def test_marker_sits_beside_the_disk(tmp_path: Path) -> None:
    """The marker is the disk path plus the provision suffix."""
    marker = provision_marker.marker_for(tmp_path / "Guest.qcow2")

    assert marker == tmp_path / "Guest.qcow2.vm-provision-sha256"


def test_fingerprint_is_stable_for_the_same_inputs(tmp_path: Path) -> None:
    """Hashing twice over unchanged inputs yields the same value."""
    first = provision_marker.fingerprint(_vm(), tmp_path, _credentials())
    second = provision_marker.fingerprint(_vm(), tmp_path, _credentials())

    assert first == second
    assert len(first) == 64


def test_fingerprint_changes_with_the_guest_config(tmp_path: Path) -> None:
    """A file under the guest config directory changes the fingerprint."""
    guest_dir = tmp_path / "guests" / "Guest"
    guest_dir.mkdir(parents=True)
    before = provision_marker.fingerprint(_vm(), tmp_path, _credentials())

    (guest_dir / "guest.nix").write_text("{}\n")

    assert provision_marker.fingerprint(_vm(), tmp_path, _credentials()) != before


def test_fingerprint_changes_with_a_manifest_field(tmp_path: Path) -> None:
    """A manifest field the guest cares about changes the fingerprint."""
    before = provision_marker.fingerprint(_vm(), tmp_path, _credentials())

    after = provision_marker.fingerprint(
        _vm(hostname="Renamed"), tmp_path, _credentials()
    )

    assert after != before


def test_fingerprint_changes_with_the_credentials(tmp_path: Path) -> None:
    """Rotating the guest password changes the fingerprint."""
    before = provision_marker.fingerprint(_vm(), tmp_path, _credentials())

    rotated = Credentials(
        owner="owner", username="user", password="other", ssh_public_key=None
    )

    assert provision_marker.fingerprint(_vm(), tmp_path, rotated) != before


@pytest.mark.parametrize("recorded", ["", "stale"])
def test_matches_rejects_a_different_record(tmp_path: Path, recorded: str) -> None:
    """A missing or differing marker does not match."""
    marker = provision_marker.marker_for(tmp_path / "Guest.qcow2")
    if recorded:
        marker.write_text(f"{recorded}\n")

    assert provision_marker.matches(marker, "expected") is False


def test_refresh_then_match(tmp_path: Path) -> None:
    """Refreshing writes a value the next check accepts."""
    marker = provision_marker.marker_for(tmp_path / "Guest.qcow2")

    provision_marker.refresh(marker, "expected")

    assert provision_marker.matches(marker, "expected") is True


def _windows_vm(iso_url: str | None) -> manifest.Vm:
    """Return a Windows manifest entry with ``iso_url``."""
    document: dict[str, JSON] = {
        **_DOCUMENT,
        "type": "Windows",
        "Windows": {"edition": "pro", "isoUrl": iso_url},
    }
    return manifest.Vm(id="Windows", type="Windows", document=document)


def _windows_fingerprint(root: Path, vm: manifest.Vm, options: Options) -> str:
    """Return the Windows type fingerprint for the checkout ``root``."""
    return provision_marker.type_fingerprint(
        root / "src" / "nucleus_vm",
        "Windows",
        credentials=_credentials(),
        vm=vm,
        options=options,
    )


def test_windows_type_fingerprint_is_stable(tmp_path: Path) -> None:
    """Unchanged Windows resolution inputs hash to the same fingerprint."""
    vm = _windows_vm("https://example.test/win11.iso")
    options = Options(windows_iso_source="url", windows_iso_retries=1)

    first = _windows_fingerprint(tmp_path, vm, options)
    second = _windows_fingerprint(tmp_path, vm, options)

    assert first == second
    assert len(first) == 64


def test_windows_type_fingerprint_changes_with_iso_url(tmp_path: Path) -> None:
    """Changing the resolved URL changes the fingerprint."""
    before = _windows_fingerprint(
        tmp_path, _windows_vm("https://example.test/a.iso"), Options()
    )
    after = _windows_fingerprint(
        tmp_path, _windows_vm("https://example.test/b.iso"), Options()
    )

    assert after != before


def test_windows_type_fingerprint_changes_with_source(tmp_path: Path) -> None:
    """Changing the ISO source changes the fingerprint."""
    vm = _windows_vm(None)
    before = _windows_fingerprint(tmp_path, vm, Options(windows_iso_source="auto"))
    after = _windows_fingerprint(tmp_path, vm, Options(windows_iso_source="mido"))

    assert after != before


def test_windows_type_fingerprint_changes_with_retries(tmp_path: Path) -> None:
    """Changing the retry count changes the fingerprint."""
    vm = _windows_vm(None)
    before = _windows_fingerprint(tmp_path, vm, Options(windows_iso_retries=0))
    after = _windows_fingerprint(tmp_path, vm, Options(windows_iso_retries=2))

    assert after != before


def test_windows_type_fingerprint_changes_with_explicit_iso_path(
    tmp_path: Path,
) -> None:
    """Changing the explicit ISO path changes the fingerprint."""
    vm = _windows_vm(None)
    before = _windows_fingerprint(tmp_path, vm, Options(windows_iso="one.iso"))
    after = _windows_fingerprint(tmp_path, vm, Options(windows_iso="two.iso"))

    assert after != before


def test_windows_type_fingerprint_changes_with_mido_script_contents(
    tmp_path: Path,
) -> None:
    """Changing the Mido script bytes changes the fingerprint."""
    script = (
        tmp_path / "vendor" / "qvm-create-windows-qube" / "windows" / "isos" / "mido.sh"
    )
    script.parent.mkdir(parents=True)
    script.write_text("one\n", encoding="utf-8")
    vm = _windows_vm(None)
    options = Options(windows_iso_source="mido")
    before = _windows_fingerprint(tmp_path, vm, options)

    script.write_text("two\n", encoding="utf-8")

    assert _windows_fingerprint(tmp_path, vm, options) != before


def test_windows_type_fingerprint_changes_with_override_script_contents(
    tmp_path: Path,
) -> None:
    """Changing an overridden Mido script changes the fingerprint."""
    script = tmp_path / "custom-mido.sh"
    script.write_text("one\n", encoding="utf-8")
    vm = _windows_vm(None)
    options = Options(windows_iso_source="mido", mido_script=str(script))
    before = _windows_fingerprint(tmp_path, vm, options)

    script.write_text("two\n", encoding="utf-8")

    assert _windows_fingerprint(tmp_path, vm, options) != before


def test_windows_type_fingerprint_changes_with_override_patch_contents(
    tmp_path: Path,
) -> None:
    """Changing an overridden Mido patch changes the fingerprint."""
    patch = tmp_path / "custom.patch"
    patch.write_text("one\n", encoding="utf-8")
    vm = _windows_vm(None)
    options = Options(windows_iso_source="mido", mido_patch_file=str(patch))
    before = _windows_fingerprint(tmp_path, vm, options)

    patch.write_text("two\n", encoding="utf-8")

    assert _windows_fingerprint(tmp_path, vm, options) != before
