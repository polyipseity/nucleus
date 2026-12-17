"""Behavioural tests for `nucleus.core.symlinks`."""

import re
from collections.abc import Callable, Sequence
from pathlib import Path

import pytest

from nucleus.core import process, symlinks

"""Public API of this test module (empty)."""
__all__ = ()

r"""The prefix Windows puts on a link target it made from a drive path."""
_EXTENDED_LENGTH = "\\\\?\\"


def _resolved(link: Path) -> Path:
    """Return what ``link`` points at, resolved.

    WHY resolve: Windows reports an absolute symlink target in its
    extended-length form, so the stored target never equals the source path the
    caller passed; both resolve to the same path there.
    """
    return link.resolve()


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


def test_finalize_managed_links_protects_each_link_then_writes_the_document(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every declared link is hardened before the manifest is published."""
    calls: list[tuple[str, ...]] = []
    monkeypatch.setattr(symlinks.sys, "platform", "darwin")
    monkeypatch.setattr(symlinks.process, "run", _recorder(calls, ok=True))
    first = tmp_path / "first"
    second = tmp_path / "second"
    first.symlink_to(tmp_path)
    second.symlink_to(tmp_path)
    manifest = tmp_path / "root" / "symlinks.json"
    document = '["/one","/two"]'

    symlinks.finalize_managed_links(manifest, (str(first), "", str(second)), document)

    assert calls == [
        ("/usr/bin/chflags", "-h", "uchg", str(first)),
        ("/usr/bin/chflags", "-h", "uchg", str(second)),
    ]
    assert manifest.read_text(encoding="utf-8") == f"{document}\n"


def test_finalize_managed_links_refuses_a_path_link_generation_missed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A listed path that is not a symlink aborts before the manifest is written."""
    calls: list[tuple[str, ...]] = []
    monkeypatch.setattr(symlinks.sys, "platform", "darwin")
    monkeypatch.setattr(symlinks.process, "run", _recorder(calls, ok=True))
    manifest = tmp_path / "symlinks.json"
    absent = tmp_path / "absent"

    with pytest.raises(
        symlinks.ManagedSymlinkError,
        match=re.escape(f"expected managed symlink at {absent}"),
    ):
        symlinks.finalize_managed_links(manifest, (str(absent),), "[]")

    assert calls == []
    assert not manifest.exists()


def test_unprotect_links_clears_only_the_paths_that_are_symlinks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Provision runs before linkGeneration, so an absent path is not an error."""
    calls: list[tuple[str, ...]] = []
    monkeypatch.setattr(symlinks.sys, "platform", "darwin")
    monkeypatch.setattr(symlinks.process, "run", _recorder(calls, ok=True))
    link = tmp_path / "link"
    link.symlink_to(tmp_path)
    real = tmp_path / "real"
    real.write_text("x", encoding="utf-8")

    symlinks.unprotect_links(("", str(link), str(real), str(tmp_path / "absent")))

    assert calls == [("/usr/bin/chflags", "-h", "nouchg", str(link))]


def test_manage_paths_protects_only_the_rows_that_are_not_writable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A writable row clears a stale flag; an immutable row is hardened."""
    calls: list[tuple[str, ...]] = []
    monkeypatch.setattr(symlinks.sys, "platform", "darwin")
    monkeypatch.setattr(symlinks.process, "run", _recorder(calls, ok=True))
    writable = tmp_path / "writable"
    immutable = tmp_path / "immutable"
    writable.symlink_to(tmp_path)
    immutable.symlink_to(tmp_path)
    rows = (
        symlinks.ManagedPath(path=str(writable), writable=True),
        symlinks.ManagedPath(path=str(immutable)),
    )

    symlinks.manage_paths(symlinks.ManageAction.PROTECT, "ctx", rows)

    assert calls == [
        ("/usr/bin/chflags", "-h", "nouchg", str(writable)),
        ("/usr/bin/chflags", "-h", "uchg", str(immutable)),
    ]


def test_manage_paths_unprotects_every_row(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The unprotect pass ignores the writable flag, because both kinds block a replace."""
    calls: list[tuple[str, ...]] = []
    monkeypatch.setattr(symlinks.sys, "platform", "darwin")
    monkeypatch.setattr(symlinks.process, "run", _recorder(calls, ok=True))
    writable = tmp_path / "writable"
    immutable = tmp_path / "immutable"
    writable.symlink_to(tmp_path)
    immutable.symlink_to(tmp_path)
    rows = (
        symlinks.ManagedPath(path=str(writable), writable=True),
        symlinks.ManagedPath(path=str(immutable)),
    )

    symlinks.manage_paths(symlinks.ManageAction.UNPROTECT, "ctx", rows)

    assert calls == [
        ("/usr/bin/chflags", "-h", "nouchg", str(writable)),
        ("/usr/bin/chflags", "-h", "nouchg", str(immutable)),
    ]


def test_manage_paths_verifies_a_present_link(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A present path passes, including one that resolves through a symlink."""
    monkeypatch.setattr(symlinks.sys, "platform", "darwin")
    monkeypatch.setattr(symlinks.process, "run", _recorder([], ok=True))
    target = tmp_path / "target"
    target.write_text("x", encoding="utf-8")
    link = tmp_path / "link"
    link.symlink_to(target)

    symlinks.manage_paths(
        symlinks.ManageAction.VERIFY,
        "ctx",
        (symlinks.ManagedPath(path=str(link)),),
    )


@pytest.mark.parametrize(
    ("missing", "message"),
    [
        ("absent", "does not exist after the seeders ran"),
        ("dangling", "is dangling; its target no longer exists"),
    ],
)
def test_manage_paths_verify_names_the_failure(
    missing: str, message: str, tmp_path: Path
) -> None:
    """An absent path and a dangling link are both hard errors with their own line."""
    path = tmp_path / missing
    if missing == "dangling":
        path.symlink_to(tmp_path / "gone")

    with pytest.raises(symlinks.ManagedSymlinkError, match=message):
        symlinks.manage_paths(
            symlinks.ManageAction.VERIFY,
            "ctx",
            (symlinks.ManagedPath(path=str(path)),),
        )


def test_seed_writable_symlink_points_at_the_live_checkout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The link target is the live root joined with the declared relative path."""
    root = tmp_path / "repo"
    source = root / "src" / "users" / "default" / "rumdl" / "rumdl.toml"
    source.parent.mkdir(parents=True)
    source.write_text("x", encoding="utf-8")
    monkeypatch.setattr(symlinks.repo, "repository_root", lambda: root)
    target = tmp_path / "home" / ".config" / "rumdl" / "rumdl.toml"

    symlinks.seed_writable_symlink(target, "src/users/default/rumdl/rumdl.toml", "")

    assert _resolved(target) == source.resolve()


def test_seed_writable_symlink_is_idempotent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A link that already names the source is left alone, flag included."""
    calls: list[tuple[str, ...]] = []
    monkeypatch.setattr(symlinks.sys, "platform", "darwin")
    monkeypatch.setattr(symlinks.process, "run", _recorder(calls, ok=True))
    root = tmp_path / "repo"
    source = root / "source"
    source.parent.mkdir(parents=True)
    source.write_text("x", encoding="utf-8")
    monkeypatch.setattr(symlinks.repo, "repository_root", lambda: root)
    target = tmp_path / "target"
    target.symlink_to(source)

    symlinks.seed_writable_symlink(target, "source", "host")

    assert _resolved(target) == source.resolve()
    assert calls == []


def test_seed_writable_symlink_replaces_a_stale_link_after_unprotecting_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The previous protect pass may have made the old link immutable."""
    calls: list[tuple[str, ...]] = []
    monkeypatch.setattr(symlinks.sys, "platform", "darwin")
    monkeypatch.setattr(symlinks.process, "run", _recorder(calls, ok=True))
    root = tmp_path / "repo"
    source = root / "source"
    source.parent.mkdir(parents=True)
    source.write_text("x", encoding="utf-8")
    monkeypatch.setattr(symlinks.repo, "repository_root", lambda: root)
    target = tmp_path / "target"
    target.symlink_to(tmp_path / "old")

    symlinks.seed_writable_symlink(target, "source", "host")

    assert _resolved(target) == source.resolve()
    assert calls == [("/usr/bin/chflags", "-h", "nouchg", str(target))]


def test_seed_writable_symlink_refuses_to_clobber_a_real_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A real file at the target is not recoverable, so it aborts the apply."""
    root = tmp_path / "repo"
    source = root / "source"
    source.parent.mkdir(parents=True)
    source.write_text("x", encoding="utf-8")
    monkeypatch.setattr(symlinks.repo, "repository_root", lambda: root)
    target = tmp_path / "target"
    target.write_text("real", encoding="utf-8")

    with pytest.raises(
        symlinks.ManagedSymlinkError, match="exists and is not a symlink"
    ):
        symlinks.seed_writable_symlink(target, "source", "host")


def test_seed_writable_symlink_refuses_a_dangling_source(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A missing source would create a dangling link, so it is an error."""
    monkeypatch.setattr(symlinks.repo, "repository_root", lambda: tmp_path)

    with pytest.raises(
        symlinks.ManagedSymlinkError, match="source path does not exist"
    ):
        symlinks.seed_writable_symlink(tmp_path / "target", "src/missing.toml", "host")


def test_seed_writable_symlink_refuses_an_absolute_repo_relative_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An absolute path would escape the checkout, so the boundary refuses it."""
    monkeypatch.setattr(symlinks.repo, "repository_root", lambda: tmp_path)

    with pytest.raises(
        symlinks.ManagedSymlinkError, match="repo-rel-path must be relative"
    ):
        symlinks.seed_writable_symlink(tmp_path / "target", "/etc/passwd", "host")


def test_ensure_symlink_links_an_absolute_source_and_protects_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The editor bridge links at a resolved source and hardens the new link."""
    calls: list[tuple[str, ...]] = []
    monkeypatch.setattr(symlinks.sys, "platform", "darwin")
    monkeypatch.setattr(symlinks.process, "run", _recorder(calls, ok=True))
    source = tmp_path / "repo" / "settings.json"
    source.parent.mkdir(parents=True)
    source.write_text("{}", encoding="utf-8")
    link = tmp_path / "user" / "settings.json"

    symlinks.ensure_symlink("VS Code", source, link)

    assert _resolved(link) == source.resolve()
    assert calls == [("/usr/bin/chflags", "-h", "uchg", str(link))]


def test_ensure_symlink_leaves_a_correct_link_alone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An unchanged apply spawns no tool and rewrites nothing."""
    calls: list[tuple[str, ...]] = []
    monkeypatch.setattr(symlinks.sys, "platform", "darwin")
    monkeypatch.setattr(symlinks.process, "run", _recorder(calls, ok=True))
    source = tmp_path / "source"
    source.write_text("x", encoding="utf-8")
    link = tmp_path / "link"
    link.symlink_to(source)

    symlinks.ensure_symlink("VS Code", source, link)

    assert _resolved(link) == source.resolve()
    assert calls == []


def test_ensure_symlink_leaves_a_relative_link_that_reaches_the_source(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A link is converged when it reaches the source, however it spells the target."""
    calls: list[tuple[str, ...]] = []
    monkeypatch.setattr(symlinks.sys, "platform", "darwin")
    monkeypatch.setattr(symlinks.process, "run", _recorder(calls, ok=True))
    source = tmp_path / "source"
    source.write_text("x", encoding="utf-8")
    link = tmp_path / "link"
    link.symlink_to("source")

    assert symlinks.ensure_symlink("VS Code", source, link) is False
    assert calls == []


def test_ensure_symlink_replaces_a_stale_link_after_unprotecting_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A link left immutable by a previous apply is cleared before it is replaced."""
    calls: list[tuple[str, ...]] = []
    monkeypatch.setattr(symlinks.sys, "platform", "darwin")
    monkeypatch.setattr(symlinks.process, "run", _recorder(calls, ok=True))
    source = tmp_path / "source"
    source.write_text("x", encoding="utf-8")
    link = tmp_path / "link"
    link.symlink_to(tmp_path / "old")

    symlinks.ensure_symlink("VS Code", source, link)

    assert _resolved(link) == source.resolve()
    assert calls == [
        ("/usr/bin/chflags", "-h", "nouchg", str(link)),
        ("/usr/bin/chflags", "-h", "uchg", str(link)),
    ]


def test_ensure_symlink_accepts_a_source_that_does_not_exist_yet(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A dangling link whose target still matches is the converged state.

    The wallpaper bridges seed before the decrypted asset exists, and a link
    that already names the resolved source is not churn worth reporting.
    """
    calls: list[tuple[str, ...]] = []
    monkeypatch.setattr(symlinks.sys, "platform", "darwin")
    monkeypatch.setattr(symlinks.process, "run", _recorder(calls, ok=True))
    source = tmp_path / "absent.json"
    link = tmp_path / "link"
    link.symlink_to(source)

    symlinks.ensure_symlink("provision-wallpaper", source, link)

    assert link.is_symlink()
    assert calls == []


def test_ensure_symlink_refuses_to_clobber_a_real_file(tmp_path: Path) -> None:
    """A real file where the link belongs needs a human, so it aborts the apply."""
    link = tmp_path / "settings.json"
    link.write_text("real", encoding="utf-8")

    with pytest.raises(
        symlinks.ManagedSymlinkError, match="exists and is not a symlink"
    ):
        symlinks.ensure_symlink("VS Code", tmp_path / "source", link)

    assert link.read_text(encoding="utf-8") == "real"


def _overlay(tmp_path: Path) -> tuple[Path, Path]:
    """Return an overlay root holding two first-level entries, and a link target."""
    root = tmp_path / "repo"
    overlay = root / "src" / "users" / "default" / "agents"
    (overlay / "agents").mkdir(parents=True)
    (overlay / "instructions").mkdir()
    (overlay / "settings.json").write_text("{}", encoding="utf-8")
    return root, tmp_path / "target"


def test_converge_overlay_links_links_each_entry_the_skips_do_not_name(
    tmp_path: Path,
) -> None:
    """Every overlay entry becomes one link, and a skipped name stays absent."""
    root, target = _overlay(tmp_path)
    target.mkdir()
    reported: list[str] = []

    symlinks.converge_overlay_links(
        "agents",
        target,
        user="test-user",
        config="agents",
        root=root,
        advice="merge and remove it",
        directories_only=True,
        skips=frozenset({"settings.json"}),
        report=reported.append,
    )

    assert (
        _resolved(target / "agents")
        == (root / "src/users/default/agents/agents").resolve()
    )
    assert (target / "instructions").is_symlink()
    assert not (target / "settings.json").exists()
    assert sorted(reported) == sorted(
        [
            f"linked {target / 'agents'} -> {root / 'src/users/default/agents/agents'}",
            (
                f"linked {target / 'instructions'} -> "
                f"{root / 'src/users/default/agents/instructions'}"
            ),
        ]
    )


def test_converge_overlay_links_links_a_file_only_when_directories_are_not_required(
    tmp_path: Path,
) -> None:
    """A config whose first-level files another step deploys keeps them unlinked."""
    root, target = _overlay(tmp_path)
    target.mkdir()

    symlinks.converge_overlay_links(
        "agents",
        target,
        user="test-user",
        config="agents",
        root=root,
        advice="merge and remove it",
        directories_only=False,
        skips=frozenset(),
        report=lambda line: None,
    )

    assert (target / "settings.json").is_symlink()

    target = tmp_path / "second"
    target.mkdir()
    symlinks.converge_overlay_links(
        "agents",
        target,
        user="test-user",
        config="agents",
        root=root,
        advice="merge and remove it",
        directories_only=True,
        skips=frozenset(),
        report=lambda line: None,
    )

    assert (target / "agents").is_symlink()
    assert not (target / "settings.json").is_symlink()


def test_converge_overlay_links_reports_nothing_on_the_second_run(
    tmp_path: Path,
) -> None:
    """A converged set is left alone, so a repeated pass writes and reports nothing."""
    root, target = _overlay(tmp_path)
    target.mkdir()
    symlinks.converge_overlay_links(
        "agents",
        target,
        user="test-user",
        config="agents",
        root=root,
        advice="merge and remove it",
        directories_only=True,
        skips=frozenset({"settings.json"}),
        report=lambda line: None,
    )
    reported: list[str] = []

    symlinks.converge_overlay_links(
        "agents",
        target,
        user="test-user",
        config="agents",
        root=root,
        advice="merge and remove it",
        directories_only=True,
        skips=frozenset({"settings.json"}),
        report=reported.append,
    )

    assert reported == []


def test_converge_overlay_links_unprotects_before_replacing_and_protects_after(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A wrong target is cleared, replaced, and hardened in that order."""
    calls: list[tuple[str, ...]] = []
    monkeypatch.setattr(symlinks.sys, "platform", "darwin")
    monkeypatch.setattr(symlinks.process, "run", _recorder(calls, ok=True))
    root, target = _overlay(tmp_path)
    target.mkdir()
    link = target / "agents"
    link.symlink_to(tmp_path / "old")

    symlinks.converge_overlay_links(
        "agents",
        target,
        user="test-user",
        config="agents",
        root=root,
        advice="merge and remove it",
        directories_only=True,
        skips=frozenset({"instructions"}),
        report=lambda line: None,
    )

    assert _resolved(link) == (root / "src/users/default/agents/agents").resolve()
    assert calls == [
        ("/usr/bin/chflags", "-h", "nouchg", str(link)),
        ("/usr/bin/chflags", "-h", "uchg", str(link)),
    ]


def test_remove_stale_links_drops_a_dangling_managed_link_and_reports_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A link into an overlay entry that is gone is cleared, removed, and named."""
    calls: list[tuple[str, ...]] = []
    monkeypatch.setattr(symlinks.sys, "platform", "darwin")
    monkeypatch.setattr(symlinks.process, "run", _recorder(calls, ok=True))
    source = tmp_path / "overlay"
    source.mkdir()
    directory = tmp_path / "home"
    directory.mkdir()
    stale = directory / "skills"
    stale.symlink_to(source / "skills")
    reported: list[str] = []

    symlinks.remove_stale_links(
        "agents",
        directory,
        sources=(symlinks.ManagedLinkSource(source),),
        skips=frozenset(),
        report=reported.append,
    )

    assert not stale.is_symlink()
    assert reported == ["removed stale symlink for skills (source removed)"]
    assert calls == [("/usr/bin/chflags", "-h", "nouchg", str(stale))]


def test_remove_stale_links_leaves_a_dangling_link_outside_its_sources(
    tmp_path: Path,
) -> None:
    """A broken link the user made is not this step's to remove."""
    source = tmp_path / "overlay"
    source.mkdir()
    directory = tmp_path / "home"
    directory.mkdir()
    foreign = directory / "elsewhere"
    foreign.symlink_to(tmp_path / "gone")
    reported: list[str] = []

    symlinks.remove_stale_links(
        "agents",
        directory,
        sources=(symlinks.ManagedLinkSource(source),),
        skips=frozenset(),
        report=reported.append,
    )

    assert foreign.is_symlink()
    assert reported == []


def test_remove_stale_links_honours_the_suffix_and_the_skips(tmp_path: Path) -> None:
    """Only the target names a step owns are swept, and a skip is never swept."""
    source = tmp_path / "shared"
    source.mkdir()
    (source / "one.instructions.md").write_text("x", encoding="utf-8")
    directory = tmp_path / "home"
    directory.mkdir()
    skipped = directory / "skipped.mdc"
    skipped.symlink_to(source / "skipped.instructions.md")
    other = directory / "other.mdc"
    other.symlink_to(source / "other.prompt.md")
    stale = directory / "one.mdc"
    stale.symlink_to(source / "gone.instructions.md")

    symlinks.remove_stale_links(
        "cursor",
        directory,
        sources=(symlinks.ManagedLinkSource(source, ".instructions.md"),),
        skips=frozenset({"skipped.mdc"}),
        report=lambda line: None,
    )

    assert skipped.is_symlink()
    assert other.is_symlink()
    assert not stale.is_symlink()


def test_remove_stale_links_removes_a_target_that_fails_the_expected_kind(
    tmp_path: Path,
) -> None:
    """A mapped bridge expects a file, so a directory at its name is stale."""
    source = tmp_path / "shared"
    (source / "one.instructions.md").mkdir(parents=True)
    directory = tmp_path / "home"
    directory.mkdir()
    link = directory / "one.mdc"
    link.symlink_to(source / "one.instructions.md")

    symlinks.remove_stale_links(
        "cursor",
        directory,
        sources=(symlinks.ManagedLinkSource(source, ".instructions.md"),),
        skips=frozenset(),
        report=lambda line: None,
        expected=Path.is_file,
    )

    assert not link.is_symlink()


def test_remove_stale_links_reads_a_windows_extended_length_target(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    r"""A target read back in the ``\\?\`` form still names the managed source.

    WHY: Windows reports a link made from a drive path in the extended-length
    form, so a sweep that compares the stored text kept every stale link there.
    """
    source = tmp_path / "overlay"
    source.mkdir()
    directory = tmp_path / "home"
    directory.mkdir()
    stale = directory / "skills"
    stale.symlink_to(source / "skills")
    reported: list[str] = []
    real_readlink = Path.readlink

    def extended(link: Path) -> Path:
        r"""Return what ``link`` stores in the ``\\?\`` form Windows reports."""
        target = str(real_readlink(link))
        # WHY the guard: Windows already answers in this form, so prefixing it
        # again would name a different path than the sweep compares against.
        return Path(
            target if target.startswith(_EXTENDED_LENGTH) else _EXTENDED_LENGTH + target
        )

    monkeypatch.setattr(Path, "readlink", extended)

    symlinks.remove_stale_links(
        "agents",
        directory,
        sources=(symlinks.ManagedLinkSource(source),),
        skips=frozenset(),
        report=reported.append,
    )

    assert not stale.is_symlink()
    assert reported == ["removed stale symlink for skills (source removed)"]
