"""Tests for the DSC v3 application."""

import pathlib

import pytest

from nucleus.core import process
from nucleus.dsc import apply, document, engine

"""Public API of this module."""
__all__: tuple[str, ...] = ()

"""A v0.2 document carrying the wallpaper token, which the loader must reject."""
_V0_2 = """\
configurationVersion: 0.2.0
resources:
  - name: desktopBackground
    type: Microsoft.Windows/Registry
    properties:
      keyPath: HKCU\\Control Panel\\Desktop
      valueName: Wallpaper
      valueData:
        String: __NUCLEUS_ACTIVE_WALLPAPER__
"""

"""A synthetic DSC v3 document carrying the token twice to count substitutions.

The real shipped ``src/nucleus_windows/host/user/wallpaper.dsc.yml`` is read directly
by its own test.
"""
_DSC = """\
$schema: https://aka.ms/dsc/schemas/v3/bundled/config/document.json
resources:
  - name: package
    type: Microsoft.WinGet/Package
    properties:
      id: Some.Package
      source: winget
  - name: desktopBackground
    type: Microsoft.Windows/Registry
    properties:
      keyPath: HKCU\\Control Panel\\Desktop
      valueName: Wallpaper
      valueData:
        String: __NUCLEUS_ACTIVE_WALLPAPER__
  - name: desktopBackgroundCopy
    type: Microsoft.Windows/Registry
    properties:
      keyPath: HKCU\\Control Panel\\Desktop
      valueName: Wallpaper
      valueData:
        String: __NUCLEUS_ACTIVE_WALLPAPER__
"""

"""A minimal DSC document whose task action carries the user root token."""
_USER_ROOT_TOKEN_DOCUMENT = """\
$schema: https://aka.ms/dsc/schemas/v3/bundled/config/document.json
resources:
  - name: testTask
    type: Microsoft.Windows/WindowsPowerShell
    properties:
      resources:
        - name: testTaskResource
          type: Microsoft.Windows.Settings/TaskScheduler
          properties:
            TaskPath: \\nucleus\\
            TaskName: test
            Action: |
              $env:NUCLEUS_USER_ROOT = '__NUCLEUS_USER_ROOT__'
            Trigger: Daily
"""

"""A minimal DSC document whose task action carries an unknown token after a known one."""
_UNKNOWN_TOKEN_DOCUMENT = """\
$schema: https://aka.ms/dsc/schemas/v3/bundled/config/document.json
resources:
  - name: testTask
    type: Microsoft.Windows/WindowsPowerShell
    properties:
      resources:
        - name: testTaskResource
          type: Microsoft.Windows.Settings/TaskScheduler
          properties:
            TaskPath: \\nucleus\\
            TaskName: test
            Action: |
              $RepoRoot = '__NUCLEUS_REPO_ROOT__'
              $Mystery = '__NUCLEUS_MYSTERY__'
            Trigger: Daily
"""


def test_a_config_without_the_token_is_used_as_is(tmp_path: pathlib.Path) -> None:
    """The tracked file is never replaced when nothing needs substituting."""
    config = tmp_path / "dsc.yml"
    config.write_text(_DSC.replace("__NUCLEUS_ACTIVE_WALLPAPER__", "D:\\bg.png"))
    assert apply.apply_configuration(config, run=False) == config


def test_the_given_wallpaper_wins(tmp_path: pathlib.Path) -> None:
    """An explicit path beats the registry value."""
    config = tmp_path / "dsc.yml"
    config.write_text(_DSC)
    resolved = apply.apply_configuration(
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
    resolved = apply.apply_configuration(
        config, existing_wallpaper="D:\\registry.png", run=False
    )
    assert "D:\\registry.png" in resolved.read_text()


def test_the_pictures_directory_is_the_last_resort(tmp_path: pathlib.Path) -> None:
    """With neither a path nor a registry value the managed directory is used."""
    config = tmp_path / "dsc.yml"
    config.write_text(_DSC)
    resolved = apply.apply_configuration(
        config, fallback_wallpaper=tmp_path / "wallpapers", run=False
    )
    assert str(tmp_path / "wallpapers") in resolved.read_text()


def test_a_missing_config_is_an_error(tmp_path: pathlib.Path) -> None:
    """There is nothing to apply, and that is named."""
    with pytest.raises(FileNotFoundError, match="WinGet DSC configuration not found"):
        apply.apply_configuration(tmp_path / "absent.yml")


def test_the_shipped_wallpaper_token_resolves_to_a_plain_scalar(
    tmp_path: pathlib.Path,
) -> None:
    """The real wallpaper document keeps a Windows path literal after substitution."""
    config = (
        pathlib.Path(__file__).resolve().parents[4]
        / "src"
        / "nucleus_windows"
        / "host"
        / "user"
        / "wallpaper.dsc.yml"
    )
    resolved = apply.apply_configuration(
        config, wallpaper_path="D:\\bg.png", temp_dir=tmp_path, run=False
    )
    loaded = document.load(resolved)
    wallpaper = next(
        resource
        for resource in loaded.resources
        if resource.properties.get("valueName") == "Wallpaper"
    )
    assert wallpaper.properties["valueData"] == {"String": "D:\\bg.png"}


def test_a_v0_2_copy_is_rejected_before_the_engine_runs(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A v0.2 document raises ApplyError naming it before any process starts."""
    config = tmp_path / "dsc.yml"
    config.write_text(_V0_2)
    launched: list[tuple[str, ...]] = []
    monkeypatch.setattr(engine.shutil, "which", lambda _name: "/fake/dsc")
    monkeypatch.setattr(
        engine.stream,
        "run",
        lambda argv, **_o: (
            launched.append(tuple(argv))
            or process.Completed(argv=tuple(argv), returncode=0, stdout="", stderr="")
        ),
    )
    with pytest.raises(apply.ApplyError) as caught:
        apply.apply_configuration(config, wallpaper_path="D:\\bg.png")
    message = str(caught.value)
    assert str(config) in message
    assert "configurationVersion" in message
    assert launched == []


def test_a_failing_engine_run_names_the_config_and_captured_output(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The engine's status and output reach the apply failure."""
    config = tmp_path / "dsc.yml"
    config.write_text(_DSC.replace("__NUCLEUS_ACTIVE_WALLPAPER__", "D:\\bg.png"))
    monkeypatch.setattr(engine.shutil, "which", lambda _name: "/fake/dsc")
    monkeypatch.setattr(
        engine.stream,
        "run",
        lambda argv, **_o: process.Completed(
            argv=tuple(argv),
            returncode=3,
            stdout="stdout detail\n",
            stderr="stderr detail\n",
        ),
    )
    with pytest.raises(apply.ApplyError) as caught:
        apply.apply_configuration(config)
    message = str(caught.value)
    assert str(config) in message
    assert "exit code 3" in message
    assert "stdout detail" in message
    assert "stderr detail" in message


def test_the_engine_runs_dsc_config_set_with_the_substituted_document(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The apply hands the temporary copy to the DSC v3 engine."""
    config = tmp_path / "dsc.yml"
    config.write_text(_DSC)
    monkeypatch.setattr(engine.shutil, "which", lambda _name: "/fake/dsc")
    launched: list[tuple[str, ...]] = []

    def _run(argv: tuple[str, ...], **options: object) -> process.Completed:
        """Record the engine invocation and return success."""
        assert options["check"] is False
        launched.append(tuple(argv))
        return process.Completed(argv=tuple(argv), returncode=0, stdout="", stderr="")

    monkeypatch.setattr(engine.stream, "run", _run)
    resolved = apply.apply_configuration(config, wallpaper_path="D:\\bg.png")
    assert resolved != config
    assert "D:\\bg.png" in resolved.read_text()
    assert config.read_text() == _DSC
    assert launched == [("dsc", "config", "set", "--file", str(resolved))]


def test_dsc_substitutes_user_root_token_with_quote_doubling(
    tmp_path: pathlib.Path,
) -> None:
    """A user root path containing an apostrophe stays a valid single-quoted literal."""
    config = tmp_path / "task.dsc.yml"
    config.write_text(_USER_ROOT_TOKEN_DOCUMENT)
    resolved = apply.apply_configuration(
        config,
        user_root=r"C:\Users\O'Brien\AppData\Local\nucleus",
        temp_dir=tmp_path,
        run=False,
    )
    text = resolved.read_text()
    assert apply.USER_ROOT_TOKEN not in text
    assert (
        "$env:NUCLEUS_USER_ROOT = 'C:\\Users\\O''Brien\\AppData\\Local\\nucleus'"
        in text
    )
    assert config.read_text() == _USER_ROOT_TOKEN_DOCUMENT


def test_dsc_rejects_missing_user_root_token_value(tmp_path: pathlib.Path) -> None:
    """A document carrying the user root token without a value raises ApplyError."""
    config = tmp_path / "task.dsc.yml"
    config.write_text(_USER_ROOT_TOKEN_DOCUMENT)
    with pytest.raises(apply.ApplyError) as caught:
        apply.apply_configuration(config, temp_dir=tmp_path, run=False)
    message = str(caught.value)
    assert str(config) in message
    assert apply.USER_ROOT_TOKEN in message
    assert "no user root" in message


def test_dsc_rejects_unknown_nucleus_placeholder(tmp_path: pathlib.Path) -> None:
    """An unknown token left after known substitutions raises a concrete ApplyError."""
    config = tmp_path / "task.dsc.yml"
    config.write_text(_UNKNOWN_TOKEN_DOCUMENT)
    with pytest.raises(apply.ApplyError) as caught:
        apply.apply_configuration(
            config, repo_root=r"C:\repo", temp_dir=tmp_path, run=False
        )
    message = str(caught.value)
    assert str(config) in message
    assert "__NUCLEUS_MYSTERY__" in message
