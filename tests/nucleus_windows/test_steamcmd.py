"""Tests for the SteamCMD provisioner."""

import pathlib
import zipfile

import pytest

from nucleus_windows import steamcmd

"""Public API of this module."""
__all__: tuple[str, ...] = ()


def _rimsort_repo(tmp_path: pathlib.Path, overlay: str | None = None) -> pathlib.Path:
    """Return a repository root holding one user's RimSort settings.

    The overlay is written under the name the repository ships, so a resolver
    asking for the original's name finds nothing.
    """
    users = tmp_path / "src" / "users" / "poly" / "rimsort"
    users.mkdir(parents=True)
    (users / "rimsort.json").write_text(
        '{"instances": {"Default": {"steamcmd_install_path": "~/rimsort"}},'
        ' "other": {"kept": true}}'
    )
    (tmp_path / "src" / "users" / "default" / "rimsort").mkdir(parents=True)
    if overlay is not None:
        (users / "Windows.rimsort.json").write_text(overlay)
    return tmp_path


def test_the_shipped_overlay_name_is_accepted(tmp_path: pathlib.Path) -> None:
    """The repository ships `<Host>.rimsort.json`, which the original never read."""
    repo = _rimsort_repo(
        tmp_path,
        overlay='{"instances": {"Default": {"steamcmd_install_path": "~/overridden"}}}',
    )
    home = tmp_path / "home"
    home.mkdir()
    created = steamcmd.provision_steamcmd(
        [steamcmd.SteamCmdUser("poly", home)],
        repo,
        enabled=True,
        host_key="Windows",
        download=_archive(tmp_path),
    )
    assert created == (home / "overridden" / "steamcmd",)


def _archive(tmp_path: pathlib.Path) -> pathlib.Path:
    """Return a SteamCMD-shaped archive holding the executable."""
    path = tmp_path / "steamcmd.zip"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("steamcmd.exe", "binary")
        archive.writestr("public/readme.txt", "readme")
    return path


def test_steamcmd_installs_to_the_declared_path(tmp_path: pathlib.Path) -> None:
    """`~` expands to the user's home, and the archive lands in `steamcmd`."""
    repo = _rimsort_repo(tmp_path)
    home = tmp_path / "home"
    home.mkdir()
    created = steamcmd.provision_steamcmd(
        [steamcmd.SteamCmdUser("poly", home)],
        repo,
        enabled=True,
        host_key="Windows",
        download=_archive(tmp_path),
    )
    target = home / "rimsort" / "steamcmd"
    assert created == (target,)
    assert (target / "steamcmd.exe").read_text() == "binary"
    assert (target / "public" / "readme.txt").is_file()


def test_an_existing_install_is_left_alone(tmp_path: pathlib.Path) -> None:
    """A second apply provisions nothing."""
    repo = _rimsort_repo(tmp_path)
    home = tmp_path / "home"
    target = home / "rimsort" / "steamcmd"
    target.mkdir(parents=True)
    (target / "steamcmd.exe").write_text("already")
    assert (
        steamcmd.provision_steamcmd(
            [steamcmd.SteamCmdUser("poly", home)],
            repo,
            enabled=True,
            host_key="Windows",
            download=_archive(tmp_path),
        )
        == ()
    )
    assert (target / "steamcmd.exe").read_text() == "already"


def test_the_host_overlay_wins(tmp_path: pathlib.Path) -> None:
    """The overlay replaces the install path rather than adding a second one."""
    repo = _rimsort_repo(
        tmp_path,
        overlay='{"instances": {"Default": {"steamcmd_install_path": "~/overridden"}}}',
    )
    home = tmp_path / "home"
    home.mkdir()
    created = steamcmd.provision_steamcmd(
        [steamcmd.SteamCmdUser("poly", home)],
        repo,
        enabled=True,
        host_key="Windows",
        download=_archive(tmp_path),
    )
    assert created == (home / "overridden" / "steamcmd",)


def test_a_user_without_the_key_is_skipped(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """No declared path means nothing to provision, and it is said."""
    repo = _rimsort_repo(
        tmp_path,
        overlay='{"instances": {"Default": {"steamcmd_install_path": ""}}}',
    )
    reported: list[str] = []
    monkeypatch.setattr(
        steamcmd, "_report", lambda _c, m, level=None: reported.append(m)
    )
    assert (
        steamcmd.provision_steamcmd(
            [steamcmd.SteamCmdUser("poly", tmp_path)],
            repo,
            enabled=True,
            host_key="Windows",
            download=_archive(tmp_path),
        )
        == ()
    )
    assert reported == ["No steamcmd_install_path for poly; skipping."]


def test_disabling_provisions_nothing(tmp_path: pathlib.Path) -> None:
    """Cleanup removes the settings keys and not the binary directory."""
    assert (
        steamcmd.provision_steamcmd(
            [steamcmd.SteamCmdUser("poly", tmp_path)],
            tmp_path,
            enabled=False,
            host_key="Windows",
            download=tmp_path / "absent.zip",
        )
        == ()
    )
