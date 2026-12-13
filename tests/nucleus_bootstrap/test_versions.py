"""Tests for the bootstrap env-file reader and its key derivation."""

from pathlib import Path

import pytest

from nucleus_bootstrap import versions
from nucleus_bootstrap.console import BootstrapError

"""Public API of this test module (empty)."""
__all__ = ()

"""A representative dependency env file, mirroring the real sections."""
_VERSION_FILE = """# Bootstrap dependency pins.
# --- PROVISION: POSIX -----------------------------------------------------

NUCLEUS_BUN_VERSION=1.4.4
NUCLEUS_GNUPG_INSTALLER_SHA256=ABC
NUCLEUS_GNUPG_VERSION=2.5.21
NUCLEUS_LIBNOTIFY_SCOPE=linux
NUCLEUS_NIX_INSTALLER_URL=https://example.invalid/install

# --- CHECK-ONLY: POSIX ----------------------------------------------------

NUCLEUS_YQ_VERSION=4.53.3

# --- PROVISION: WINDOWS ---------------------------------------------------

NUCLEUS_BUN_VERSION=1.4.4
NUCLEUS_SOPS_VERSION=3.11.0

# --- CHECK-ONLY: WINDOWS --------------------------------------------------

NUCLEUS_ACTIONLINT_VERSION=1.7.12
"""


def _write(tmp_path: Path) -> Path:
    """Write the sample env file and return its path."""
    path = tmp_path / "bootstrap.env"
    path.write_text(_VERSION_FILE, encoding="utf-8")
    return path


def test_sections_keep_file_order(tmp_path: Path) -> None:
    """Each section lists its keys in the order the file declares them."""
    pinned = versions.load(_write(tmp_path))
    assert pinned.keys("posixProvision") == (
        "NUCLEUS_BUN_VERSION",
        "NUCLEUS_GNUPG_INSTALLER_SHA256",
        "NUCLEUS_GNUPG_VERSION",
        "NUCLEUS_LIBNOTIFY_SCOPE",
        "NUCLEUS_NIX_INSTALLER_URL",
    )
    assert pinned.keys("posixCheck") == ("NUCLEUS_YQ_VERSION",)
    assert pinned.keys("windowsProvision") == (
        "NUCLEUS_BUN_VERSION",
        "NUCLEUS_SOPS_VERSION",
    )
    assert pinned.keys("windowsCheck") == ("NUCLEUS_ACTIONLINT_VERSION",)


def test_values_and_versions_are_available(tmp_path: Path) -> None:
    """The parsed pins feed both the installer and the package versions."""
    pinned = versions.load(_write(tmp_path))
    assert (
        pinned.required("NUCLEUS_NIX_INSTALLER_URL")
        == "https://example.invalid/install"
    )
    assert pinned.tool_version("sops") == "3.11.0"


def test_same_digest_reads_the_value_not_the_spelling() -> None:
    """The same digest compares equal in either case, in either argument."""
    digest = "ea6f9dee2cccd83287432625b8b399173805add81d27067fcaf019c0c4da1ad8"
    assert versions.same_digest(digest.upper(), digest)
    assert versions.same_digest(digest, digest.upper())


def test_same_digest_separates_different_digests() -> None:
    """A changed character is still a mismatch, whatever the case."""
    digest = "ea6f9dee2cccd83287432625b8b399173805add81d27067fcaf019c0c4da1ad8"
    changed = f"{digest[:-1]}0"
    assert not versions.same_digest(digest.upper(), changed)
    assert not versions.same_digest(digest, changed.upper())


@pytest.mark.parametrize(
    ("key", "tool"),
    (
        ("NUCLEUS_BUN_VERSION", "bun"),
        ("NUCLEUS_GNUPG_INSTALLER_DATE", "gnupg"),
        ("NUCLEUS_GNUPG_INSTALLER_SHA256", "gnupg"),
        ("NUCLEUS_NIX_INSTALLER_URL", "nix"),
        ("NUCLEUS_LIBNOTIFY_SCOPE", "libnotify"),
        ("NUCLEUS_CHECK_JSONSCHEMA_VERSION", "check-jsonschema"),
        ("NUCLEUS_SSH_TO_AGE_VERSION", "ssh-to-age"),
    ),
)
def test_keys_map_to_the_tool_names(key: str, tool: str) -> None:
    """Suffix stripping and case folding match both scripts."""
    assert versions.tool_for_key(key) == tool


def test_scope_is_read_when_declared(tmp_path: Path) -> None:
    """A platform scope is returned verbatim, and no key returns ``None``."""
    pinned = versions.load(_write(tmp_path))
    assert versions.tool_scope(pinned, "libnotify") == "linux"
    assert versions.tool_scope(pinned, "bun") is None


def test_missing_file_is_reported(tmp_path: Path) -> None:
    """An absent env file is the shell's hard error naming the path."""
    path = tmp_path / "absent.env"
    with pytest.raises(BootstrapError) as raised:
        versions.load(path)
    assert str(raised.value) == f"expected bootstrap versions file at {path}"


def test_missing_required_pin_is_reported(tmp_path: Path) -> None:
    """A missing installer pin is named with the file it belongs to."""
    pinned = versions.load(_write(tmp_path))
    with pytest.raises(BootstrapError) as raised:
        pinned.required("NUCLEUS_ABSENT")
    assert str(raised.value) == f"NUCLEUS_ABSENT missing in {pinned.path}"
