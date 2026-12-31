"""Behavioural tests for `nucleus_utils.wallpapers`, the activation gallery verb."""

import json
import sys
from pathlib import Path

import pytest

from nucleus.core import process
from nucleus.core.cli import render_help
from nucleus_utils import wallpapers
from nucleus_utils.spec import COMMAND_SPEC
from tests.src.nucleus_utils.support import invoke_utils

"""Public API of this test module (empty)."""
__all__ = ()

"""The gallery verb is the POSIX activation path.

WHY: it locks the gallery with POSIX modes and the Darwin immutable flag, while
``os.chmod`` on Windows only toggles the read-only attribute and ignores every
other bit, so the mode assertions cannot hold there. Windows provisions
wallpapers through ``nucleus_windows.wallpapers`` instead.
"""
pytestmark = pytest.mark.skipif(
    sys.platform == "win32",
    reason="the gallery verb runs from POSIX activation",
)


@pytest.fixture(autouse=True)
def _plain_output(monkeypatch: pytest.MonkeyPatch) -> None:
    """Disable colour and pin the non-Darwin branch with no desktop surface."""
    monkeypatch.setenv("NO_COLOR", "1")
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(wallpapers.shutil, "which", lambda name: None)


def _completed(returncode: int = 0, stderr: str = "") -> process.Completed:
    """Return a captured result with the given status."""
    return process.Completed(argv=(), returncode=returncode, stdout="", stderr=stderr)


"""The converge module invocation the activation passes."""
_CONVERGE_MODULE = "nucleus_macos.wallpaper_store"


def _args(
    pictures: Path,
    sops_dir: Path,
    *,
    items: tuple[tuple[str, str], ...] = (),
    plain: tuple[tuple[str, str], ...] = (),
    desktoppr: Path | None = None,
    converge: str | None = None,
) -> tuple[str, ...]:
    """Return one ``provision`` command line for the given inputs."""
    return (
        "provision",
        "--pictures",
        str(pictures),
        "--sops-dir",
        str(sops_dir),
        "--desktoppr",
        "" if desktoppr is None else str(desktoppr),
        "--items",
        json.dumps(
            [{"secretName": secret, "wallpaperName": name} for secret, name in items]
        ),
        "--plain",
        json.dumps(
            [{"fileName": name, "sourcePath": source} for name, source in plain]
        ),
        "--converge",
        converge if converge is not None else _CONVERGE_MODULE,
    )


def _secret(sops_dir: Path, name: str, payload: str) -> Path:
    """Write one decrypted secret and return its path."""
    sops_dir.mkdir(parents=True, exist_ok=True)
    path = sops_dir / name
    path.write_text(payload, encoding="utf-8")
    return path


def test_bare_and_help_invocations_print_the_verb_help(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A first run is discoverable and harmless."""
    assert invoke_utils(wallpapers, ()) == 0
    assert capsys.readouterr().out == render_help(COMMAND_SPEC, command=("wallpaper",))

    assert invoke_utils(wallpapers, ("--help",)) == 0
    assert capsys.readouterr().out == render_help(COMMAND_SPEC, command=("wallpaper",))


def test_unknown_verb_is_an_error(capsys: pytest.CaptureFixture[str]) -> None:
    """A mistyped verb converges nothing silently."""
    assert invoke_utils(wallpapers, ("prune",)) == 2
    assert "unknown command 'prune'" in capsys.readouterr().err


def test_a_missing_option_is_an_error(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A call site that loses an argument reports which one rather than guessing."""
    args = _args(tmp_path / "gallery", tmp_path / "sops")
    assert invoke_utils(wallpapers, args[:-2]) == 2
    assert "missing required option: --converge" in capsys.readouterr().err


def test_an_unknown_option_is_an_error(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """An option this verb does not read never passes silently."""
    args = _args(tmp_path / "gallery", tmp_path / "sops") + ("--desktopp", "x")
    assert invoke_utils(wallpapers, args) == 2
    assert "unknown option '--desktopp'" in capsys.readouterr().err


def test_a_missing_secret_warns_and_stops_the_pass(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The gallery is not half written when a decrypted secret is absent."""
    pictures = tmp_path / "gallery"
    sops_dir = tmp_path / "sops"
    sops_dir.mkdir()
    assert (
        invoke_utils(
            wallpapers, _args(pictures, sops_dir, items=(("gone", "gone.jpg"),))
        )
        == 1
    )
    captured = capsys.readouterr()
    assert "missing decrypted secret at" in captured.err
    assert "warning" in captured.err
    assert not (pictures / "gone.jpg").exists()


def test_the_copy_is_read_only_and_follows_a_changed_secret(tmp_path: Path) -> None:
    """A gallery file is replaced when its secret changes and never left writable."""
    pictures = tmp_path / "gallery"
    sops_dir = tmp_path / "sops"
    secret = _secret(sops_dir, "wallpaper_one", "first")
    args = _args(pictures, sops_dir, items=(("wallpaper_one", "one.png"),))
    assert invoke_utils(wallpapers, args) == 0

    deployed = pictures / "one.png"
    assert deployed.read_text(encoding="utf-8") == "first"
    assert deployed.stat().st_mode & 0o777 == 0o444

    secret.write_text("second", encoding="utf-8")
    assert invoke_utils(wallpapers, args) == 0
    assert deployed.read_text(encoding="utf-8") == "second"


def test_a_symlinked_gallery_path_is_refused(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Nothing is written through a link that points outside the managed folder."""
    target = tmp_path / "elsewhere"
    target.mkdir()
    pictures = tmp_path / "gallery"
    pictures.symlink_to(target)

    assert invoke_utils(wallpapers, _args(pictures, tmp_path / "sops")) == 1
    assert "is a symlink, refusing to manage wallpapers there." in (
        capsys.readouterr().err
    )
    assert not any(target.iterdir())


def test_a_plain_file_at_the_gallery_path_is_refused(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A real file where the folder belongs is reported, not replaced."""
    pictures = tmp_path / "gallery"
    pictures.write_text("not a folder", encoding="utf-8")

    assert invoke_utils(wallpapers, _args(pictures, tmp_path / "sops")) == 1
    assert "exists but is not a directory" in capsys.readouterr().err


def test_stale_entries_go_and_the_descriptor_stays(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A gallery entry the overlay no longer names is dropped; the XML is not a wallpaper."""
    pictures = tmp_path / "gallery"
    pictures.mkdir()
    sops_dir = tmp_path / "sops"
    _secret(sops_dir, "wallpaper_kept", "kept")
    (pictures / "kept.png").write_text("old", encoding="utf-8")
    (pictures / "dropped.png").write_text("stale", encoding="utf-8")
    (pictures / "wallpaper-gallery.xml").write_text("<background/>", encoding="utf-8")

    assert (
        invoke_utils(
            wallpapers,
            _args(pictures, sops_dir, items=(("wallpaper_kept", "kept.png"),)),
        )
        == 0
    )

    captured = capsys.readouterr().out
    assert (pictures / "kept.png").read_text(encoding="utf-8") == "kept"
    assert not (pictures / "dropped.png").exists()
    assert (pictures / "wallpaper-gallery.xml").exists()
    assert "removed stale wallpaper dropped.png" in captured


def test_a_stale_link_is_unprotected_and_removed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A tracked link that lost its overlay source goes, and its target is untouched."""
    pictures = tmp_path / "gallery"
    pictures.mkdir()
    sops_dir = tmp_path / "sops"
    _secret(sops_dir, "wallpaper_kept", "kept")
    source = tmp_path / "source.jpg"
    source.write_text("plain", encoding="utf-8")
    stale = tmp_path / "retired.jpg"
    stale.write_text("retired", encoding="utf-8")
    (pictures / "retired.jpg").symlink_to(stale)
    monkeypatch.setattr(wallpapers.repo, "repository_root", lambda: tmp_path)

    assert (
        invoke_utils(
            wallpapers,
            _args(
                pictures,
                sops_dir,
                items=(("wallpaper_kept", "kept.png"),),
                plain=(("source.jpg", "source.jpg"),),
            ),
        )
        == 0
    )

    assert not (pictures / "retired.jpg").is_symlink()
    assert stale.exists()
    assert (pictures / "source.jpg").readlink() == source


def test_a_gallery_with_no_wallpaper_is_a_failure(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """An empty gallery is reported rather than handed to the desktop."""
    pictures = tmp_path / "gallery"
    pictures.mkdir()
    (pictures / "wallpaper-gallery.xml").write_text("<background/>", encoding="utf-8")

    assert invoke_utils(wallpapers, _args(pictures, tmp_path / "sops")) == 1
    assert "no decrypted wallpapers found in" in capsys.readouterr().err


def test_a_missing_plain_source_is_refused(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A plain overlay entry whose file is gone is reported, not linked dangling."""
    pictures = tmp_path / "gallery"
    sops_dir = tmp_path / "sops"
    _secret(sops_dir, "wallpaper_kept", "kept")

    assert (
        invoke_utils(
            wallpapers,
            _args(
                pictures,
                sops_dir,
                items=(("wallpaper_kept", "kept.png"),),
                plain=(("gone.jpg", str(tmp_path / "nowhere.jpg")),),
            ),
        )
        == 1
    )
    assert "is missing, cannot link gone.jpg" in capsys.readouterr().err


def test_gnome_writes_the_slideshow_and_sets_both_picture_keys(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Both GNOME picture keys point at one descriptor naming every slide once."""
    pictures = tmp_path / "gallery"
    sops_dir = tmp_path / "sops"
    _secret(sops_dir, "wallpaper_one", "one")
    _secret(sops_dir, "wallpaper_two", "two")
    seen: list[tuple[str, ...]] = []

    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(wallpapers.shutil, "which", lambda name: "/usr/bin/gsettings")
    monkeypatch.setattr(
        wallpapers.stream,
        "run",
        lambda argv, **options: seen.append(tuple(argv)) or _completed(),
    )

    assert (
        invoke_utils(
            wallpapers,
            _args(
                pictures,
                sops_dir,
                items=(("wallpaper_one", "one.png"), ("wallpaper_two", "two.png")),
            ),
        )
        == 0
    )

    descriptor = pictures / "wallpaper-gallery.xml"
    written = descriptor.read_text(encoding="utf-8")
    assert written.count("<static>") == 2
    assert written.count('<transition type="overlay">') == 2
    assert str(pictures / "one.png") in written
    assert descriptor.stat().st_mode & 0o777 == 0o444
    assert seen == [
        (
            "gsettings",
            "set",
            "org.gnome.desktop.background",
            "picture-uri",
            f"file://{descriptor}",
        ),
        (
            "gsettings",
            "set",
            "org.gnome.desktop.background",
            "picture-uri-dark",
            f"file://{descriptor}",
        ),
    ]


def test_gnome_refuses_a_failed_picture_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A key gsettings refuses fails the pass instead of leaving the desktop stale."""
    pictures = tmp_path / "gallery"
    sops_dir = tmp_path / "sops"
    _secret(sops_dir, "wallpaper_one", "one")

    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(wallpapers.shutil, "which", lambda name: "/usr/bin/gsettings")
    monkeypatch.setattr(wallpapers.stream, "run", lambda argv, **options: _completed(1))

    assert (
        invoke_utils(
            wallpapers, _args(pictures, sops_dir, items=(("wallpaper_one", "one.png"),))
        )
        == 1
    )
    assert "failed to set GNOME picture-uri to wallpaper gallery XML." in (
        capsys.readouterr().err
    )


def test_macos_sets_desktoppr_and_the_immutable_lock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """desktoppr receives the resolved folder with its trailing dot, then the lock returns."""
    pictures = tmp_path / "gallery"
    sops_dir = tmp_path / "sops"
    _secret(sops_dir, "wallpaper_one", "one")
    desktoppr = tmp_path / "desktoppr"
    desktoppr.write_text("#!/bin/sh\n", encoding="utf-8")
    desktoppr.chmod(0o755)
    converge = _CONVERGE_MODULE
    seen: list[tuple[str, ...]] = []

    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(
        wallpapers.stream,
        "run",
        lambda argv, **options: seen.append(tuple(argv)) or _completed(),
    )

    assert (
        invoke_utils(
            wallpapers,
            _args(
                pictures,
                sops_dir,
                items=(("wallpaper_one", "one.png"),),
                desktoppr=desktoppr,
                converge=converge,
            ),
        )
        == 0
    )

    resolved = pictures.resolve()
    store = Path.home() / (
        "Library/Application Support/com.apple.wallpaper/Store/Index.plist"
    )
    assert [argv for argv in seen if argv[0] == str(desktoppr)] == [
        (str(desktoppr), "all", f"{resolved}/.")
    ]
    assert [argv for argv in seen if converge in argv] == [
        (sys.executable, "-m", converge, str(store), str(resolved))
    ]
    assert seen[-1] == ("/usr/bin/chflags", "uchg", str(resolved))
    assert pictures.stat().st_mode & 0o777 == 0o555


def test_macos_reports_a_missing_desktoppr(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A desktoppr that cannot run is a failure naming the binary."""
    pictures = tmp_path / "gallery"
    sops_dir = tmp_path / "sops"
    _secret(sops_dir, "wallpaper_one", "one")
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(wallpapers.stream, "run", lambda argv, **options: _completed())

    assert (
        invoke_utils(
            wallpapers,
            _args(
                pictures,
                sops_dir,
                items=(("wallpaper_one", "one.png"),),
                desktoppr=tmp_path / "missing-desktoppr",
            ),
        )
        == 1
    )
    assert "desktoppr is not executable at" in capsys.readouterr().err


def test_macos_store_refusal_is_a_warning(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A store macOS locks is reported once and does not fail the apply."""
    pictures = tmp_path / "gallery"
    sops_dir = tmp_path / "sops"
    _secret(sops_dir, "wallpaper_one", "one")
    desktoppr = tmp_path / "desktoppr"
    desktoppr.write_text("#!/bin/sh\n", encoding="utf-8")
    desktoppr.chmod(0o755)
    converge = _CONVERGE_MODULE

    def fake(argv: tuple[str, ...], **options: object) -> process.Completed:
        """Refuse only the store converge."""
        return _completed(3) if converge in argv else _completed()

    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(wallpapers.stream, "run", fake)

    assert (
        invoke_utils(
            wallpapers,
            _args(
                pictures,
                sops_dir,
                items=(("wallpaper_one", "one.png"),),
                desktoppr=desktoppr,
                converge=converge,
            ),
        )
        == 0
    )
    assert "macOS refused write access to the wallpaper store" in (
        capsys.readouterr().err
    )


def test_macos_store_failure_is_an_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Any other store failure names the status and fails the pass."""
    pictures = tmp_path / "gallery"
    sops_dir = tmp_path / "sops"
    _secret(sops_dir, "wallpaper_one", "one")
    desktoppr = tmp_path / "desktoppr"
    desktoppr.write_text("#!/bin/sh\n", encoding="utf-8")
    desktoppr.chmod(0o755)
    converge = _CONVERGE_MODULE

    def fake(argv: tuple[str, ...], **options: object) -> process.Completed:
        """Fail only the store converge."""
        return _completed(1) if converge in argv else _completed()

    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(wallpapers.stream, "run", fake)

    assert (
        invoke_utils(
            wallpapers,
            _args(
                pictures,
                sops_dir,
                items=(("wallpaper_one", "one.png"),),
                desktoppr=desktoppr,
                converge=converge,
            ),
        )
        == 1
    )
    assert "failed to sync the macOS lock-screen wallpaper" in (capsys.readouterr().err)


def test_a_malformed_item_list_is_an_error(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A row without its wallpaper name is reported rather than narrowed to a default."""
    args = list(_args(tmp_path / "gallery", tmp_path / "sops"))
    args[args.index("--items") + 1] = json.dumps([{"secretName": "only"}])
    assert invoke_utils(wallpapers, tuple(args)) == 2
    assert (
        "utils: error: --items: each entry needs a non-empty string 'wallpaperName'"
        in capsys.readouterr().err
    )
