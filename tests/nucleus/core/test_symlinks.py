"""Behavioural tests for `nucleus.core.symlinks`."""

from collections.abc import Callable, Sequence
from pathlib import Path

import pytest

from nucleus.core import process, symlinks

"""Public API of this test module (empty)."""
__all__ = ()


def _recorder(
    calls: list[tuple[str, ...]], *, ok: bool, stderr: str = ""
) -> Callable[..., process.Completed]:
    """Return a ``process.run`` stand-in that records the argv and answers."""

    def run(argv: Sequence[str], **_options: object) -> process.Completed:
        """Record one command and answer it."""
        calls.append(tuple(argv))
        return process.Completed(
            argv=tuple(argv), returncode=0 if ok else 1, stdout="", stderr=stderr
        )

    return run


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


def test_protect_symlink_runs_chflags_on_darwin(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The Darwin arm sets the immutable flag on the link itself."""
    calls: list[tuple[str, ...]] = []
    monkeypatch.setattr(symlinks.sys, "platform", "darwin")
    monkeypatch.setattr(symlinks.process, "run", _recorder(calls, ok=True))
    link = tmp_path / "link"
    link.symlink_to(tmp_path)

    symlinks.protect_symlink("ctx", link)

    assert calls == [("/usr/bin/chflags", "-h", "uchg", str(link))]


def test_unprotect_symlink_clears_the_flag_it_set(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The clear is the inverse flag on the same tool."""
    calls: list[tuple[str, ...]] = []
    monkeypatch.setattr(symlinks.sys, "platform", "darwin")
    monkeypatch.setattr(symlinks.process, "run", _recorder(calls, ok=True))
    link = tmp_path / "link"
    link.symlink_to(tmp_path)

    symlinks.unprotect_symlink("ctx", link)

    assert calls == [("/usr/bin/chflags", "-h", "nouchg", str(link))]


def test_protect_symlink_does_nothing_off_darwin(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Linux has no user-scope equivalent, so the contract is detection there."""
    calls: list[tuple[str, ...]] = []
    monkeypatch.setattr(symlinks.sys, "platform", "linux")
    monkeypatch.setattr(symlinks.process, "run", _recorder(calls, ok=True))
    link = tmp_path / "link"
    link.symlink_to(tmp_path)

    symlinks.protect_symlink("ctx", link)

    assert calls == []


def test_protect_symlink_skips_a_path_that_is_not_there(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The post-link-generation seeders run before the links exist."""
    calls: list[tuple[str, ...]] = []
    monkeypatch.setattr(symlinks.sys, "platform", "darwin")
    monkeypatch.setattr(symlinks.process, "run", _recorder(calls, ok=True))

    symlinks.protect_symlink("ctx", tmp_path / "absent")

    assert calls == []


def test_a_refused_flag_names_its_context_and_the_tool_output(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A genuine flag failure is raised, never reported as success."""
    monkeypatch.setattr(symlinks.sys, "platform", "darwin")
    monkeypatch.setattr(
        symlinks.process,
        "run",
        _recorder([], ok=False, stderr="Operation not permitted"),
    )
    link = tmp_path / "link"
    link.symlink_to(tmp_path)

    with pytest.raises(symlinks.SymlinkFlagError, match="ctx: could not protect"):
        symlinks.protect_symlink("ctx", link)
