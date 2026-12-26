"""Pin the wallpaper inventory: what it deploys, drops, and refuses."""

import shutil
import sys
from collections.abc import Callable, Mapping
from pathlib import Path

import pytest

from nucleus.core import process, stream
from nucleus.core.jsonio import JSON
from nucleus_windows import service_entries, wallpapers

"""Public API of this test module (empty)."""
__all__ = ()


def _completed(
    returncode: int, stdout: str = "", stderr: str = ""
) -> process.Completed:
    """Return a canned child result."""
    return process.Completed(
        argv=(), returncode=returncode, stdout=stdout, stderr=stderr
    )


def _repo(
    tmp_path: Path,
    user: str,
    *,
    blobs: tuple[str, ...] = (),
    images: tuple[str, ...] = (),
    default_blobs: tuple[str, ...] = (),
    default_images: tuple[str, ...] = (),
) -> Path:
    """Write an overlay tree for ``user`` and return the repository root."""
    root = tmp_path / "repo"
    for owner, encrypted, plain in (
        ("default", default_blobs, default_images),
        (user, blobs, images),
    ):
        base = root / "src" / "users" / owner / "wallpapers"
        for directory, names in (("encrypted", encrypted), ("wallpapers", plain)):
            entry = base / directory
            entry.mkdir(parents=True, exist_ok=True)
            for name in names:
                (entry / name).write_bytes(b"source")
    return root


def _deployed(tmp_path: Path) -> Path:
    """Return the deployed-wallpaper directory under ``tmp_path``."""
    return tmp_path / "Pictures" / "wallpapers"


def _home(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> str:
    """Point the invoking user's home at ``tmp_path`` and return that user's name."""
    monkeypatch.setenv("HOME", str(tmp_path))
    return tmp_path.name


def _decryptor(log: list[Path], payload: bytes = b"pixels"):
    """Return a decryptor that records the source it was handed."""

    def decrypt(source: Path) -> bytes:
        """Record ``source`` and answer the plaintext."""
        log.append(source)
        return payload

    return decrypt


def _document_decryptor(
    log: list[Path], document: Mapping[str, JSON]
) -> Callable[[Path], Mapping[str, JSON]]:
    """Return a document decryptor that records the source it was handed."""

    def decrypt(source: Path) -> Mapping[str, JSON]:
        """Record ``source`` and answer ``document``."""
        log.append(source)
        return document

    return decrypt


def test_a_missing_output_directory_removes_nothing(tmp_path: Path) -> None:
    """An absent deploy directory is an answer, not a fault."""
    repo = _repo(tmp_path, "tester", blobs=("a.png.sops",))
    wallpapers.remove_stale(_deployed(tmp_path), repo_root=repo, user="tester")
    assert not _deployed(tmp_path).exists()


def test_a_deployed_file_no_overlay_names_is_removed(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The overlay is the authority, so a file it no longer lists goes."""
    repo = _repo(tmp_path, "tester", blobs=("a.png.sops",))
    deployed = _deployed(tmp_path)
    deployed.mkdir(parents=True)
    (deployed / "a.png").write_bytes(b"managed")
    (deployed / "stale.png").write_bytes(b"stale")
    wallpapers.remove_stale(deployed, repo_root=repo, user="tester")
    assert sorted(entry.name for entry in deployed.iterdir()) == ["a.png"]
    assert "wallpapers: Removed stale wallpaper: stale.png" in capsys.readouterr().out


def test_a_plain_overlay_image_keeps_its_deployed_copy(tmp_path: Path) -> None:
    """An encrypted blob and a plain image both name managed wallpapers."""
    repo = _repo(tmp_path, "tester", blobs=("a.png.sops",), images=("b.jpg",))
    deployed = _deployed(tmp_path)
    deployed.mkdir(parents=True)
    for name in ("a.png", "b.jpg"):
        (deployed / name).write_bytes(b"managed")
    wallpapers.remove_stale(deployed, repo_root=repo, user="tester")
    assert sorted(entry.name for entry in deployed.iterdir()) == ["a.png", "b.jpg"]


def test_theme_metadata_is_never_removed(tmp_path: Path) -> None:
    """Windows writes a theme file beside the images and it is not a wallpaper."""
    repo = _repo(tmp_path, "tester", blobs=("a.png.sops",))
    deployed = _deployed(tmp_path)
    deployed.mkdir(parents=True)
    (deployed / "theme.xml").write_bytes(b"<theme/>")
    wallpapers.remove_stale(deployed, repo_root=repo, user="tester")
    assert (deployed / "theme.xml").is_file()


def test_a_read_only_stale_file_is_still_removed(tmp_path: Path) -> None:
    """A stale read-only file has its read-only attribute cleared before deletion."""
    repo = _repo(tmp_path, "tester", blobs=("a.png.sops",))
    deployed = _deployed(tmp_path)
    deployed.mkdir(parents=True)
    stale = deployed / "stale.png"
    stale.write_bytes(b"stale")
    stale.chmod(0o444)
    wallpapers.remove_stale(deployed, repo_root=repo, user="tester")
    assert not stale.exists()


def test_membership_ignores_case(tmp_path: Path) -> None:
    """Membership is case-insensitive, so case never decides."""
    repo = _repo(tmp_path, "tester", images=("Bird.PNG",))
    deployed = _deployed(tmp_path)
    deployed.mkdir(parents=True)
    (deployed / "bird.png").write_bytes(b"managed")
    wallpapers.remove_stale(deployed, repo_root=repo, user="tester")
    assert (deployed / "bird.png").is_file()


def test_an_empty_overlay_removes_nothing(tmp_path: Path) -> None:
    """With no managed source at all, every deployed file is unclaimed and kept."""
    repo = _repo(tmp_path, "tester")
    deployed = _deployed(tmp_path)
    deployed.mkdir(parents=True)
    (deployed / "kept.png").write_bytes(b"kept")
    wallpapers.remove_stale(deployed, repo_root=repo, user="tester")
    assert (deployed / "kept.png").is_file()


def test_a_failed_removal_is_a_warning_naming_the_file(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A file that cannot be deleted is reported and the sweep continues."""
    repo = _repo(tmp_path, "tester", blobs=("a.png.sops",))
    deployed = _deployed(tmp_path)
    deployed.mkdir(parents=True)
    vanished = deployed / "vanished.png"
    monkeypatch.setattr(wallpapers, "_deployed_files", lambda _path: iter([vanished]))
    wallpapers.remove_stale(deployed, repo_root=repo, user="tester")
    err = capsys.readouterr().err
    assert "wallpapers: warning: failed to remove stale wallpaper 'vanished.png': " in (
        err
    )


def test_a_missing_overlay_entry_is_an_error_naming_both_paths(
    tmp_path: Path,
) -> None:
    """An overlay with neither a per-user nor a default entry cannot be trusted."""
    deployed = _deployed(tmp_path)
    deployed.mkdir(parents=True)
    with pytest.raises(wallpapers.WallpaperError) as raised:
        wallpapers.remove_stale(deployed, repo_root=tmp_path / "repo", user="tester")
    assert str(raised.value) == (
        "Resolve-UserConfigFirstLevelEntry: no source found for user 'tester', "
        "config 'wallpapers', entry 'encrypted' "
        f"(tried '{tmp_path / 'repo' / 'src' / 'users' / 'tester' / 'wallpapers' / 'encrypted'}' "
        f"and '{tmp_path / 'repo' / 'src' / 'users' / 'default' / 'wallpapers' / 'encrypted'}')"
    )


def test_no_managed_source_returns_none_and_says_so(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A run with nothing to deploy reports the skip and names no active file."""
    user = _home(monkeypatch, tmp_path)
    repo = _repo(tmp_path, user)
    active = wallpapers.sync_inventory(
        repo_root=repo, users=[user], decrypt=_decryptor([])
    )
    assert active is None
    assert not _deployed(tmp_path).exists()
    assert capsys.readouterr().out == (
        "wallpaper-inventory: No overlay wallpaper sources found for user "
        f"{user}; skipping.\n"
        "wallpaper-inventory: No overlay wallpaper sources found for specified "
        "users; skipping wallpaper sync.\n"
    )


def test_a_user_without_sources_is_skipped_and_the_next_one_served(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """One empty overlay does not stop the other users' wallpapers."""
    user = _home(monkeypatch, tmp_path)
    repo = _repo(tmp_path, user, blobs=("a.png.sops",))
    (repo / "src" / "users" / "empty" / "wallpapers" / "encrypted").mkdir(parents=True)
    (repo / "src" / "users" / "empty" / "wallpapers" / "wallpapers").mkdir()
    active = wallpapers.sync_inventory(
        repo_root=repo, users=["empty", user], decrypt=_decryptor([])
    )
    assert active == _deployed(tmp_path) / "a.png"
    err = capsys.readouterr()
    assert "No overlay wallpaper sources found for user empty; skipping." in err.out


def test_an_encrypted_blob_is_written_read_only_from_the_decryptor(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The decryptor's bytes land at the stem path and the file is frozen after."""
    user = _home(monkeypatch, tmp_path)
    repo = _repo(tmp_path, user, blobs=("bird.png.sops",))
    log: list[Path] = []
    active = wallpapers.sync_inventory(
        repo_root=repo, users=[user], decrypt=_decryptor(log)
    )
    target = _deployed(tmp_path) / "bird.png"
    assert active == target
    assert target.read_bytes() == b"pixels"
    assert target.stat().st_mode & 0o222 == 0
    assert log == [
        repo / "src" / "users" / user / "wallpapers" / "encrypted" / "bird.png.sops"
    ]
    out = capsys.readouterr().out
    assert f"wallpaper-inventory: Materializing wallpaper for {user}: bird" in out
    assert "wallpaper-inventory: Wallpaper sync complete." in out


def test_a_deployed_read_only_copy_is_unfrozen_before_it_is_replaced(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Materializing over a frozen copy would fail, so the write bit comes first."""
    user = _home(monkeypatch, tmp_path)
    repo = _repo(tmp_path, user, blobs=("bird.png.sops",))
    deployed = _deployed(tmp_path)
    deployed.mkdir(parents=True)
    stale = deployed / "bird.png"
    stale.write_bytes(b"old")
    stale.chmod(0o444)
    wallpapers.sync_inventory(
        repo_root=repo, users=[user], decrypt=_decryptor([], b"new")
    )
    assert stale.read_bytes() == b"new"
    assert stale.stat().st_mode & 0o222 == 0


def test_a_plain_image_is_linked_to_its_overlay_source(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A plain image is a writable symlink, never a copy."""
    user = _home(monkeypatch, tmp_path)
    repo = _repo(tmp_path, user, images=("sea.webp",))
    active = wallpapers.sync_inventory(
        repo_root=repo, users=[user], decrypt=_decryptor([])
    )
    target = _deployed(tmp_path) / "sea.webp"
    source = repo / "src" / "users" / user / "wallpapers" / "wallpapers" / "sea.webp"
    assert target.is_symlink()
    assert target.resolve() == source
    assert active == target
    assert (
        f"wallpaper-inventory: Linking unencrypted wallpaper for {user}: sea.webp"
        in capsys.readouterr().out
    )


def test_only_image_names_are_linked(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The overlay's other files, such as its placeholder, are not wallpapers."""
    user = _home(monkeypatch, tmp_path)
    repo = _repo(tmp_path, user, images=("sea.webp", "notes.txt", ".gitkeep"))
    wallpapers.sync_inventory(repo_root=repo, users=[user], decrypt=_decryptor([]))
    assert [entry.name for entry in _deployed(tmp_path).iterdir()] == ["sea.webp"]


def test_encrypted_blobs_precede_plain_links_so_the_first_deployed_file_wins(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The active wallpaper is the first materialized one, with encrypted blobs before plain images."""
    user = _home(monkeypatch, tmp_path)
    repo = _repo(tmp_path, user, blobs=("a.png.sops",), images=("b.png",))
    active = wallpapers.sync_inventory(
        repo_root=repo, users=[user], decrypt=_decryptor([])
    )
    assert active == _deployed(tmp_path) / "a.png"
    assert sorted(entry.name for entry in _deployed(tmp_path).iterdir()) == [
        "a.png",
        "b.png",
    ]


def test_users_are_served_in_sorted_order(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The first deployed file follows the sorted user order."""
    user = _home(monkeypatch, tmp_path)
    profiles = tmp_path / "profiles"
    monkeypatch.setattr(wallpapers, "_PROFILES", profiles)
    repo = _repo(tmp_path, user, blobs=("a.png.sops",))
    other = "aaa-other"
    entry = repo / "src" / "users" / other / "wallpapers" / "encrypted"
    entry.mkdir(parents=True)
    (entry / "z.png.sops").write_bytes(b"source")
    active = wallpapers.sync_inventory(
        repo_root=repo, users=[user, other], decrypt=_decryptor([])
    )
    assert active == profiles / other / "Pictures" / "wallpapers" / "z.png"


def test_a_symlink_is_protected_by_icacls_on_windows(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The deny entry is the Windows delete protection."""
    user = _home(monkeypatch, tmp_path)
    repo = _repo(tmp_path, user, images=("sea.webp",))
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setenv("USERDOMAIN", "DOMAIN")
    monkeypatch.setenv("USERNAME", "tester")
    calls: list[tuple[str, ...]] = []

    def run(argv, **_options) -> process.Completed:
        """Record the command and answer success."""
        calls.append(tuple(argv))
        return _completed(0)

    monkeypatch.setattr(stream, "run", run)
    target = _deployed(tmp_path) / "sea.webp"
    wallpapers.sync_inventory(repo_root=repo, users=[user], decrypt=_decryptor([]))
    assert calls == [
        ("icacls.exe", str(target), "/L", "/deny", "DOMAIN\\tester:(D)"),
    ]


def test_a_failed_delete_protection_raises_with_both_streams(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """An ACL that will not apply leaves an unprotected link, so the run stops."""
    user = _home(monkeypatch, tmp_path)
    repo = _repo(tmp_path, user, images=("sea.webp",))
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(stream, "run", lambda *_a, **_o: _completed(5, "denied\n"))
    target = _deployed(tmp_path) / "sea.webp"
    with pytest.raises(wallpapers.WallpaperError) as raised:
        wallpapers.sync_inventory(repo_root=repo, users=[user], decrypt=_decryptor([]))
    message = f"could not apply delete-protection ACL to {target} : denied\n"
    assert str(raised.value) == message
    assert "Sync-WallpaperInventory: error: " + message in capsys.readouterr().err


def test_no_protection_command_runs_off_windows(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A security descriptor on a link is Windows-only, so nothing is spawned."""
    user = _home(monkeypatch, tmp_path)
    repo = _repo(tmp_path, user, images=("sea.webp",))
    monkeypatch.setattr(sys, "platform", "linux")

    def run(argv, **_options) -> process.Completed:
        """Fail the test: no child may be spawned here."""
        raise AssertionError(f"unexpected command: {argv}")

    monkeypatch.setattr(stream, "run", run)
    active = wallpapers.sync_inventory(
        repo_root=repo, users=[user], decrypt=_decryptor([])
    )
    assert active == _deployed(tmp_path) / "sea.webp"


def test_the_per_user_overlay_wins_over_the_default_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Resolution is per first-level entry: the user's own copy is the source."""
    user = _home(monkeypatch, tmp_path)
    repo = _repo(tmp_path, user, blobs=("a.png.sops",), default_blobs=("c.png.sops",))
    log: list[Path] = []
    active = wallpapers.sync_inventory(
        repo_root=repo, users=[user], decrypt=_decryptor(log)
    )
    assert active == _deployed(tmp_path) / "a.png"
    assert log == [
        repo / "src" / "users" / user / "wallpapers" / "encrypted" / "a.png.sops"
    ]


def test_a_default_entry_serves_a_user_who_has_none(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A user with no overlay directory of their own falls back to the default."""
    user = _home(monkeypatch, tmp_path)
    repo = _repo(tmp_path, user, images=())
    shutil.rmtree(repo / "src" / "users" / user)
    plain = (
        repo / "src" / "users" / "default" / "wallpapers" / "wallpapers" / "sea.webp"
    )
    plain.write_bytes(b"source")
    active = wallpapers.sync_inventory(
        repo_root=repo, users=[user], decrypt=_decryptor([])
    )
    assert active == _deployed(tmp_path) / "sea.webp"


def test_the_file_error_names_the_resolved_path(tmp_path: Path) -> None:
    """A name the overlay lists but no longer holds cannot be deployed."""
    encrypted = tmp_path / "repo" / "src" / "users" / "tester" / "wallpapers"
    (encrypted / "encrypted").mkdir(parents=True)
    with pytest.raises(wallpapers.WallpaperError) as raised:
        wallpapers._resolve_file(tmp_path / "repo", "tester", "encrypted/a.png.sops")
    assert str(raised.value) == (
        "Resolve-UserConfigFile: no source found for user 'tester', config "
        "'wallpapers', relative path 'encrypted/a.png.sops' "
        f"(resolved '{encrypted / 'encrypted' / 'a.png.sops'}')"
    )


def test_a_sync_without_any_overlay_entry_names_both_paths(tmp_path: Path) -> None:
    """A user outside src/users has no overlay at all, which is an error."""
    with pytest.raises(wallpapers.WallpaperError) as raised:
        wallpapers.sync_inventory(
            repo_root=tmp_path / "repo",
            users=["tester"],
            decrypt=_decryptor([]),
        )
    assert str(raised.value) == (
        "Resolve-UserConfigFirstLevelEntry: no source found for user 'tester', "
        "config 'wallpapers', entry 'encrypted' "
        f"(tried '{tmp_path / 'repo' / 'src' / 'users' / 'tester' / 'wallpapers' / 'encrypted'}' "
        f"and '{tmp_path / 'repo' / 'src' / 'users' / 'default' / 'wallpapers' / 'encrypted'}')"
    )


def test_the_first_level_entry_error_names_the_relative_path(tmp_path: Path) -> None:
    """An overlay whose first segment is absent fails the same way a file did."""
    per_user = tmp_path / "repo" / "src" / "users" / "tester" / "wallpapers"
    default = tmp_path / "repo" / "src" / "users" / "default" / "wallpapers"
    default.mkdir(parents=True)
    with pytest.raises(wallpapers.WallpaperError) as raised:
        wallpapers._resolve_file(tmp_path / "repo", "tester", "encrypted/a.png.sops")
    assert str(raised.value) == (
        "Resolve-UserConfigFile: no first-level entry for user 'tester', config "
        "'wallpapers', relative path 'encrypted/a.png.sops' "
        f"(tried '{per_user / 'encrypted'}' and '{default / 'encrypted'}')"
    )


def test_the_deploy_directory_is_created_for_a_user_who_has_sources(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The inventory creates its deploy directory when absent."""
    user = _home(monkeypatch, tmp_path)
    repo = _repo(tmp_path, user, blobs=("a.png.sops",))
    assert not _deployed(tmp_path).exists()
    wallpapers.sync_inventory(repo_root=repo, users=[user], decrypt=_decryptor([]))
    assert _deployed(tmp_path).is_dir()


def test_plaintext_encodes_the_decrypted_data_payload(tmp_path: Path) -> None:
    """The shared helper returns the decrypted document's data as latin-1 bytes."""
    blob = tmp_path / "a.png.sops"
    log: list[Path] = []
    assert (
        wallpapers.plaintext(
            blob, decrypt=_document_decryptor(log, {"data": "caf\u00e9"})
        )
        == b"caf\xe9"
    )
    assert log == [blob]


def test_plaintext_rejects_a_document_with_no_string_data(tmp_path: Path) -> None:
    """A decrypted document without a string ``data`` payload cannot deploy."""
    blob = tmp_path / "a.png.sops"
    for document in ({}, {"data": 1}, {"data": None}):
        with pytest.raises(TypeError, match="carries no data"):
            wallpapers.plaintext(blob, decrypt=_document_decryptor([], document))


def test_wallpapers_main_decrypts_through_the_shared_plaintext_helper(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The entry point hands its blob to the shared plaintext helper."""
    user = tmp_path.name
    repo = _repo(tmp_path, user, blobs=("a.png.sops",))
    monkeypatch.setenv("HOME", str(tmp_path))
    seen: list[Path] = []

    def plaintext(
        blob: Path, *, decrypt: Callable[[Path], Mapping[str, JSON]]
    ) -> bytes:
        """Record the blob and answer bytes without running the chain."""
        del decrypt
        seen.append(blob)
        return b"pixels"

    monkeypatch.setattr(wallpapers, "plaintext", plaintext)
    assert (
        service_entries.wallpapers_main(
            [
                "--repo-root",
                str(repo),
                "--gpg-exe",
                "gpg",
                "--host-key-path",
                str(tmp_path / "machine-key"),
                "--sops-exe",
                "sops",
                "--primary-ssh-key-path",
                "",
                "--user",
                user,
                "--output-dir",
                str(tmp_path / "out"),
            ]
        )
        == 0
    )
    assert seen == [
        repo / "src" / "users" / user / "wallpapers" / "encrypted" / "a.png.sops"
    ]
    assert (tmp_path / "Pictures" / "wallpapers" / "a.png").read_bytes() == b"pixels"


def test_wallpapers_main_reports_a_malformed_decrypted_document(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A decrypted blob with no string data fails as exit 1, not a TypeError."""
    user = tmp_path.name
    repo = _repo(tmp_path, user, blobs=("a.png.sops",))
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(
        service_entries, "decrypted", lambda *_args, **_kwargs: {"data": 1}
    )
    assert (
        service_entries.wallpapers_main(
            [
                "--repo-root",
                str(repo),
                "--gpg-exe",
                "gpg",
                "--host-key-path",
                str(tmp_path / "machine-key"),
                "--sops-exe",
                "sops",
                "--primary-ssh-key-path",
                "",
                "--user",
                user,
                "--output-dir",
                str(tmp_path / "out"),
            ]
        )
        == 1
    )
    assert "carries no data" in capsys.readouterr().err
