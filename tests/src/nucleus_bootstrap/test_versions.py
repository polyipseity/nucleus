"""Tests for the flat bootstrap env-file reader and its key derivation."""

import json
from pathlib import Path

import pytest

from nucleus_bootstrap import versions
from nucleus_bootstrap.console import BootstrapError
from tests.scripts_support import REPO_ROOT

"""Public API of this test module (empty)."""
__all__ = ()

"""A representative POSIX provision env file."""
_POSIX_ENV = """# POSIX provisioning pins.

NUCLEUS_BUN_VERSION=1.4.4
NUCLEUS_GNUPG_INSTALLER_SHA256=ABC
NUCLEUS_GNUPG_VERSION=2.5.21
NUCLEUS_LIBNOTIFY_SCOPE=linux
NUCLEUS_NIX_INSTALLER_URL=https://example.invalid/install
"""

"""A representative Windows provision env file."""
_WINDOWS_ENV = """# Windows provisioning pins.

NUCLEUS_BUN_VERSION=1.4.4
NUCLEUS_SOPS_VERSION=3.11.0
"""

"""A representative shared check-only env file."""
_CHECK_ENV = """# Shared check-only pins.

NUCLEUS_YQ_VERSION=4.53.3
NUCLEUS_ACTIONLINT_VERSION=1.7.12
"""


def _write(tmp_path: Path) -> None:
    """Write the three sample env files under ``tmp_path``."""
    (tmp_path / "bootstrap.posix.env").write_text(_POSIX_ENV, encoding="utf-8")
    (tmp_path / "bootstrap.windows.env").write_text(_WINDOWS_ENV, encoding="utf-8")
    (tmp_path / "bootstrap.check.env").write_text(_CHECK_ENV, encoding="utf-8")


def test_flat_files_parse_in_order(tmp_path: Path) -> None:
    """Each flat file keeps its key order, and values merge provision then check."""
    _write(tmp_path)
    pinned = versions.load(tmp_path, "posix")
    assert pinned.path == tmp_path / "bootstrap.posix.env"
    assert pinned.check_path == tmp_path / "bootstrap.check.env"
    assert pinned.keys("provision") == (
        "NUCLEUS_BUN_VERSION",
        "NUCLEUS_GNUPG_INSTALLER_SHA256",
        "NUCLEUS_GNUPG_VERSION",
        "NUCLEUS_LIBNOTIFY_SCOPE",
        "NUCLEUS_NIX_INSTALLER_URL",
    )
    assert pinned.keys("check") == (
        "NUCLEUS_YQ_VERSION",
        "NUCLEUS_ACTIONLINT_VERSION",
    )
    assert pinned.values == {
        "NUCLEUS_BUN_VERSION": "1.4.4",
        "NUCLEUS_GNUPG_INSTALLER_SHA256": "ABC",
        "NUCLEUS_GNUPG_VERSION": "2.5.21",
        "NUCLEUS_LIBNOTIFY_SCOPE": "linux",
        "NUCLEUS_NIX_INSTALLER_URL": "https://example.invalid/install",
        "NUCLEUS_YQ_VERSION": "4.53.3",
        "NUCLEUS_ACTIONLINT_VERSION": "1.7.12",
    }
    windows = versions.load(tmp_path, "windows")
    assert windows.keys("provision") == (
        "NUCLEUS_BUN_VERSION",
        "NUCLEUS_SOPS_VERSION",
    )


def test_check_file_is_shared(tmp_path: Path) -> None:
    """Both platform loads read the same check file and its keys."""
    _write(tmp_path)
    posix = versions.load(tmp_path, "posix")
    windows = versions.load(tmp_path, "windows")
    assert posix.check_path == windows.check_path == tmp_path / "bootstrap.check.env"
    assert posix.keys("check") == windows.keys("check")
    assert posix.tool_version("yq") == windows.tool_version("yq") == "4.53.3"
    assert windows.values["NUCLEUS_ACTIONLINT_VERSION"] == "1.7.12"
    assert windows.values["NUCLEUS_SOPS_VERSION"] == "3.11.0"
    assert "NUCLEUS_SOPS_VERSION" not in posix.values


def test_missing_file_names_exact_path(tmp_path: Path) -> None:
    """An absent env file is a hard error naming its exact path."""
    _write(tmp_path)
    absent = tmp_path / "bootstrap.check.env"
    absent.unlink()
    with pytest.raises(BootstrapError) as raised:
        versions.load(tmp_path, "posix")
    assert str(raised.value) == f"expected bootstrap versions file at {absent}"


def test_missing_provision_file_names_exact_path(tmp_path: Path) -> None:
    """An absent platform file is a hard error naming the platform path."""
    _write(tmp_path)
    absent = tmp_path / "bootstrap.posix.env"
    absent.unlink()
    with pytest.raises(BootstrapError) as raised:
        versions.load(tmp_path, "posix")
    assert str(raised.value) == f"expected bootstrap versions file at {absent}"


@pytest.mark.parametrize(
    ("filename", "content", "number"),
    (
        ("bootstrap.posix.env", "# pins\nNUCLEUS_lower=1\n", 2),
        ("bootstrap.check.env", "# pins\n\nBROKEN\n", 3),
    ),
)
def test_unknown_line_is_reported(
    tmp_path: Path, filename: str, content: str, number: int
) -> None:
    """A non-comment line outside the pin pattern is rejected with its location."""
    _write(tmp_path)
    path = tmp_path / filename
    path.write_text(content, encoding="utf-8")
    line = content.splitlines()[number - 1]
    with pytest.raises(BootstrapError) as raised:
        versions.load(tmp_path, "posix")
    assert str(raised.value) == f"{path}:{number}: invalid bootstrap pin line: {line}"


def test_duplicate_key_is_reported(tmp_path: Path) -> None:
    """A repeated key in one file is rejected with its path and line."""
    _write(tmp_path)
    path = tmp_path / "bootstrap.posix.env"
    path.write_text(
        "# pins\nNUCLEUS_BUN_VERSION=1.4.4\nNUCLEUS_BUN_VERSION=1.4.5\n",
        encoding="utf-8",
    )
    with pytest.raises(BootstrapError) as raised:
        versions.load(tmp_path, "posix")
    assert str(raised.value) == (
        f"{path}:3: duplicate bootstrap pin key NUCLEUS_BUN_VERSION"
    )


def test_a_key_in_both_files_is_reported(tmp_path: Path) -> None:
    """A key declared in the platform and check files is a namespace conflict."""
    _write(tmp_path)
    path = tmp_path / "bootstrap.posix.env"
    check_path = tmp_path / "bootstrap.check.env"
    path.write_text(f"{_POSIX_ENV}NUCLEUS_YQ_VERSION=4.53.3\n", encoding="utf-8")
    with pytest.raises(BootstrapError) as raised:
        versions.load(tmp_path, "posix")
    assert str(raised.value) == (
        f"{path}: bootstrap pin key NUCLEUS_YQ_VERSION is also declared in {check_path}"
    )


def test_a_value_containing_equals_is_kept_intact(tmp_path: Path) -> None:
    """Only the first ``=`` splits a key from its value."""
    _write(tmp_path)
    (tmp_path / "bootstrap.posix.env").write_text(
        "NUCLEUS_NIX_INSTALLER_URL=https://example.invalid/install?x=1&y=2\n",
        encoding="utf-8",
    )
    pinned = versions.load(tmp_path, "posix")
    assert (
        pinned.required("NUCLEUS_NIX_INSTALLER_URL")
        == "https://example.invalid/install?x=1&y=2"
    )


def test_values_and_versions_are_available(tmp_path: Path) -> None:
    """The parsed pins feed both the installer and the package versions."""
    _write(tmp_path)
    posix = versions.load(tmp_path, "posix")
    assert (
        posix.required("NUCLEUS_NIX_INSTALLER_URL") == "https://example.invalid/install"
    )
    windows = versions.load(tmp_path, "windows")
    assert windows.tool_version("sops") == "3.11.0"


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
    _write(tmp_path)
    pinned = versions.load(tmp_path, "posix")
    assert versions.tool_scope(pinned, "libnotify") == "linux"
    assert versions.tool_scope(pinned, "bun") is None


def test_missing_required_pin_is_reported(tmp_path: Path) -> None:
    """A missing installer pin is named with the provision file it belongs to."""
    _write(tmp_path)
    pinned = versions.load(tmp_path, "posix")
    with pytest.raises(BootstrapError) as raised:
        pinned.required("NUCLEUS_ABSENT")
    assert str(raised.value) == f"NUCLEUS_ABSENT missing in {pinned.path}"


def test_missing_check_pin_names_the_check_file(tmp_path: Path) -> None:
    """An empty check pin names the shared check file that should hold it."""
    _write(tmp_path)
    (tmp_path / "bootstrap.check.env").write_text(
        "NUCLEUS_YQ_VERSION=\n", encoding="utf-8"
    )
    pinned = versions.load(tmp_path, "posix")
    with pytest.raises(BootstrapError) as raised:
        pinned.tool_version("yq")
    assert str(raised.value) == f"NUCLEUS_YQ_VERSION missing in {pinned.check_path}"


def test_tool_for_key_maps_all_pin_keys() -> None:
    """Every pin key kind maps to its tool name, including entry-owned keys."""
    assert versions.tool_for_key("NUCLEUS_UV_VERSION") == "uv"
    assert versions.tool_for_key("NUCLEUS_NIX_INSTALLER_URL") == "nix"
    assert versions.tool_for_key("NUCLEUS_PWSH_VERSION") == "pwsh"
    assert versions.tool_for_key("NUCLEUS_7ZIP_VERSION") == "7zip"


def test_managed_tool_version_pairs_ignore_entry_owned_uv_and_nix_installer_keys(
    tmp_path: Path,
) -> None:
    """Managed tool pairs skip entry-owned uv and Nix installer keys."""
    (tmp_path / "bootstrap.posix.env").write_text(
        "# pins\n"
        "NUCLEUS_7ZIP_VERSION=latest\n"
        "NUCLEUS_NIX_INSTALLER_SHA256=abc\n"
        "NUCLEUS_NIX_INSTALLER_URL=https://example.invalid/install\n"
        "NUCLEUS_SOPS_VERSION=3.11.0\n"
        "NUCLEUS_UV_VERSION=0.12.17\n",
        encoding="utf-8",
    )
    (tmp_path / "bootstrap.check.env").write_text(
        "# pins\nNUCLEUS_PWSH_VERSION=7.6.9.0\n",
        encoding="utf-8",
    )
    pinned = versions.load(tmp_path, "posix")
    assert versions.managed_tool_version_pairs(pinned, "provision") == (
        ("7zip", "latest"),
        ("sops", "3.11.0"),
    )
    assert versions.managed_tool_version_pairs(pinned, "check") == (
        ("pwsh", "7.6.9.0"),
    )


def test_real_managed_tool_pairs_are_deterministic() -> None:
    """The real env files produce deterministic managed tool/version pairs."""
    posix = versions.load(REPO_ROOT / "scripts", "posix")
    windows = versions.load(REPO_ROOT / "scripts", "windows")
    assert versions.managed_tool_version_pairs(posix, "provision") == (
        ("7zip", "latest"),
        ("gnupg", "2.5.24"),
        ("sops", "3.11.0"),
        ("ssh-to-age", "1.3.0"),
    )
    assert versions.managed_tool_version_pairs(windows, "provision") == (
        ("7zip", "latest"),
        ("dsc", "3.3.0"),
        ("gnupg", "2.5.24"),
        ("sops", "3.11.0"),
    )
    expected_check = (
        ("actionlint", "1.7.12"),
        ("bun", "1.4.4"),
        ("check-jsonschema", "0.38.0"),
        ("packer", "1.16.0"),
        ("pinact", "4.1.1"),
        ("pwsh", "7.6.9.0"),
        ("shfmt", "3.14.1"),
        ("taplo", "0.10.0"),
        ("treefmt", "2.6.0"),
        ("yamllint", "1.37.1"),
        ("yq", "4.53.3"),
        ("zizmor", "1.30.1"),
    )
    assert versions.managed_tool_version_pairs(posix, "check") == expected_check
    assert versions.managed_tool_version_pairs(windows, "check") == expected_check


def test_pwsh_and_module_minimums_resolve_from_stated_sources() -> None:
    """PowerShell comes from check env and modules come from psgallery lockfile."""
    pinned = versions.load(REPO_ROOT / "scripts", "posix")
    lockfile = REPO_ROOT / "src/lockfiles/lockfile.json"
    lock = json.loads(lockfile.read_text(encoding="utf-8"))
    assert pinned.tool_version("pwsh") == lock["winget"]["Microsoft.PowerShell"]
    assert versions.psgallery_minimums(lockfile) == tuple(
        sorted(
            (
                name,
                entry["version"] if isinstance(entry, dict) else entry,
            )
            for name, entry in lock["psgallery"].items()
        )
    )
