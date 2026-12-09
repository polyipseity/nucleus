"""Behavioural tests for `nucleus.core.symlinks`."""

from pathlib import Path

import pytest

from nucleus.core import symlinks

"""Public API of this test module (empty)."""
__all__ = ()


def test_ensure_link_parents_creates_the_manifest_directory_and_each_link_parent(
    tmp_path: Path,
) -> None:
    """Both the manifest's own directory and every declared link's directory appear."""
    manifest = tmp_path / "root" / "symlinks.json"
    links = (str(tmp_path / "home" / "data"), str(tmp_path / "home" / "a" / "b"))

    symlinks.ensure_link_parents(manifest, links)

    assert manifest.parent.is_dir()
    assert (tmp_path / "home").is_dir()
    assert (tmp_path / "home" / "a").is_dir()


def test_write_method1_manifest_writes_the_header_then_entries_in_order(
    tmp_path: Path,
) -> None:
    """The manifest opens with its comment lines and keeps each path verbatim."""
    target = tmp_path / "nested" / "method1-symlink-manifest.txt"
    entries = ("/Users/admin/.agents", "/Users/admin/two with space")

    symlinks.write_method1_manifest(target, entries)

    lines = target.read_text(encoding="utf-8").splitlines()
    assert all(line.startswith("#") for line in lines[:2])
    assert lines[2:] == list(entries)


def test_write_method1_manifest_refuses_a_relative_entry(tmp_path: Path) -> None:
    """A relative entry is an error, because the consumer's walk would then move."""
    target = tmp_path / "manifest.txt"

    with pytest.raises(
        symlinks.Method1ManifestError,
        match="manifest entry 'relative/path' is not an absolute path",
    ):
        symlinks.write_method1_manifest(target, ("/absolute", "relative/path"))

    assert not target.exists()


def test_write_method1_manifest_refuses_an_empty_entry(tmp_path: Path) -> None:
    """An empty entry is not absolute, so it is refused rather than silently dropped."""
    target = tmp_path / "manifest.txt"

    with pytest.raises(symlinks.Method1ManifestError, match="'' is not an absolute"):
        symlinks.write_method1_manifest(target, ("",))

    assert not target.exists()


def test_write_method1_manifest_rewrites_byte_identically(tmp_path: Path) -> None:
    """Repeating the same write leaves the file unchanged."""
    target = tmp_path / "manifest.txt"
    entries = ("/one", "/two")

    symlinks.write_method1_manifest(target, entries)
    first = target.read_bytes()
    symlinks.write_method1_manifest(target, entries)

    assert target.read_bytes() == first


def test_write_method1_manifest_drops_entries_the_new_write_does_not_list(
    tmp_path: Path,
) -> None:
    """A shorter rewrite replaces the previous contents instead of appending."""
    target = tmp_path / "manifest.txt"
    symlinks.write_method1_manifest(target, ("/gone", "/kept"))

    symlinks.write_method1_manifest(target, ("/kept",))

    assert "/gone" not in target.read_text(encoding="utf-8")
