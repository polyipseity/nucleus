"""Tests for the WinGet DSC application and the SteamCMD provisioner."""

import pathlib
import zipfile

import pytest

from nucleus.core import process
from nucleus_windows import winget_configuration

"""Public API of this module."""
__all__: tuple[str, ...] = ()

"""A DSC file carrying the wallpaper token twice, as a real one does."""
_DSC = """\
properties:
  resources:
    - resource: Microsoft.WinGet.DSC/WinGetPackage
      settings:
        id: Some.Package
    - resource: Microsoft.Windows.Settings/DesktopBackground
      settings:
        path: __NUCLEUS_ACTIVE_WALLPAPER__
        also: __NUCLEUS_ACTIVE_WALLPAPER__
"""


def test_a_config_without_the_token_is_used_as_is(tmp_path: pathlib.Path) -> None:
    """The tracked file is never replaced when nothing needs substituting."""
    config = tmp_path / "dsc.yml"
    config.write_text("properties: {}\n")
    assert winget_configuration.winget_configuration(config, run=False) == config


def test_the_given_wallpaper_wins(tmp_path: pathlib.Path) -> None:
    """An explicit path beats the registry value."""
    config = tmp_path / "dsc.yml"
    config.write_text(_DSC)
    resolved = winget_configuration.winget_configuration(
        config,
        wallpaper_path="D:\\bg.png",
        existing_wallpaper="D:\\other.png",
        run=False,
    )
    assert resolved != config
    assert resolved.read_text().count("D:\\bg.png") == 2
    assert config.read_text() == _DSC


def test_the_registry_value_is_the_second_choice(tmp_path: pathlib.Path) -> None:
    """Without a given path the existing wallpaper is kept."""
    config = tmp_path / "dsc.yml"
    config.write_text(_DSC)
    resolved = winget_configuration.winget_configuration(
        config, existing_wallpaper="D:\\registry.png", run=False
    )
    assert "D:\\registry.png" in resolved.read_text()


def test_the_pictures_directory_is_the_last_resort(tmp_path: pathlib.Path) -> None:
    """With neither a path nor a registry value the managed directory is used."""
    config = tmp_path / "dsc.yml"
    config.write_text(_DSC)
    resolved = winget_configuration.winget_configuration(
        config, fallback_wallpaper=tmp_path / "wallpapers", run=False
    )
    assert str(tmp_path / "wallpapers") in resolved.read_text()


def test_a_missing_config_is_an_error(tmp_path: pathlib.Path) -> None:
    """There is nothing to apply, and that is named."""
    with pytest.raises(FileNotFoundError, match="WinGet DSC configuration not found"):
        winget_configuration.winget_configuration(tmp_path / "absent.yml")


def test_a_failing_configure_names_the_exit_code(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """WinGet's status is reported rather than swallowed."""
    config = tmp_path / "dsc.yml"
    config.write_text("properties: {}\n")
    monkeypatch.setattr(
        winget_configuration.process,
        "run",
        lambda argv, **_o: process.Completed(
            argv=tuple(argv), returncode=3, stdout="", stderr=""
        ),
    )
    with pytest.raises(
        winget_configuration.DscError, match="failed for .* with exit code 3"
    ):
        winget_configuration.winget_configuration(config)


def test_the_launch_passes_the_interactivity_flags(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The defaults are explicit, so an unattended apply never prompts."""
    config = tmp_path / "dsc.yml"
    config.write_text("properties: {}\n")
    launched: list[tuple[str, ...]] = []
    monkeypatch.setattr(
        winget_configuration.process,
        "run",
        lambda argv, **_o: (
            launched.append(tuple(argv)),
            process.Completed(argv=tuple(argv), returncode=0, stdout="", stderr=""),
        )[1],
    )
    winget_configuration.winget_configuration(config)
    assert launched == [
        (
            "winget",
            "configure",
            "--accept-configuration-agreements",
            "--disable-interactivity",
            str(config),
        )
    ]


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
    created = winget_configuration.provision_steamcmd(
        [winget_configuration.SteamCmdUser("poly", home)],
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
    created = winget_configuration.provision_steamcmd(
        [winget_configuration.SteamCmdUser("poly", home)],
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
        winget_configuration.provision_steamcmd(
            [winget_configuration.SteamCmdUser("poly", home)],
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
    created = winget_configuration.provision_steamcmd(
        [winget_configuration.SteamCmdUser("poly", home)],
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
        winget_configuration, "_report", lambda _c, m, level=None: reported.append(m)
    )
    assert (
        winget_configuration.provision_steamcmd(
            [winget_configuration.SteamCmdUser("poly", tmp_path)],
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
        winget_configuration.provision_steamcmd(
            [winget_configuration.SteamCmdUser("poly", tmp_path)],
            tmp_path,
            enabled=False,
            host_key="Windows",
            download=tmp_path / "absent.zip",
        )
        == ()
    )
