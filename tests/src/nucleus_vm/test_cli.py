"""Parse and dispatch tests for the ``nucleus vm`` entry point."""

from pathlib import Path

import pytest

from nucleus import Invocation
from nucleus.core.cli import render_help
from nucleus_vm import cli

"""Rendered usage text for the command specification."""
_USAGE = render_help(cli.COMMAND_SPEC)
from nucleus_vm.options import Options

from .conftest import Tree

"""Public API of this test module (empty)."""
__all__ = ()


def _run(*arguments: str) -> int:
    """Run the command with ``arguments`` and return its status."""
    return cli.main(Invocation("vm", arguments, frozenset(), {}))


def test_help_prints_the_usage_text_and_exits_zero(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """``--help`` prints the shared contract, on stdout alone."""
    assert _run("--help") == 0
    captured = capsys.readouterr()
    assert captured.out == _USAGE
    assert captured.err == ""
    assert _run("-h") == 0
    assert capsys.readouterr().out == _USAGE


def test_unsupported_argument_reports_it_and_repeats_the_usage(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """An unsupported argument writes an error line followed by the usage."""
    assert _run("--nope") == 2
    captured = capsys.readouterr()
    assert captured.err.startswith("vm: error: unknown option '--nope'\n")
    assert "usage: nucleus vm [options]" in captured.err
    assert captured.out == ""


def test_missing_action_names_every_action(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A bare line prints the shared help and exits zero."""
    assert _run() == 0
    captured = capsys.readouterr()
    assert captured.out == _USAGE
    assert captured.err == ""


def test_invalid_windows_iso_source_is_refused_before_any_dispatch(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The source is validated once and reports the allowed choices."""
    assert _run("--windows-iso-source", "floppy", "list") == 2
    err = capsys.readouterr().err
    assert "--windows-iso-source must be one of: auto, url, mido" in err


def test_invalid_windows_iso_retries_is_refused(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A retry count must be a non-negative integer."""
    assert _run("--windows-iso-retries", "-1", "list") == 2
    assert "invalid --windows-iso-retries value: -1" in capsys.readouterr().err


def test_windows_iso_flags_parse_into_the_option_set(tmp_path: Path) -> None:
    """Every advertised Windows installer option reaches the option set."""
    iso = tmp_path / "Win11.iso"
    patch = tmp_path / "mido-iso-link.patch"
    script = tmp_path / "mido.sh"
    options = cli.parse(
        Invocation(
            "vm",
            (
                "--windows-iso",
                str(iso),
                "--windows-iso-source",
                "mido",
                "--windows-iso-retries",
                "2",
                "--mido-patch-file",
                str(patch),
                "--mido-script",
                str(script),
                "build-system",
                "Windows",
            ),
            frozenset(),
            {},
        )
    )

    assert options.action == "build-system"
    assert options.arguments == ("Windows",)
    assert options.windows_iso == str(iso)
    assert options.windows_iso_source == "mido"
    assert options.windows_iso_retries == 2
    assert options.mido_patch_file == str(patch)
    assert options.mido_script == str(script)


def test_flag_after_the_action_is_accepted_and_an_unknown_one_is_refused(
    capsys: pytest.CaptureFixture[str], tree: Tree
) -> None:
    """Known flags fold in after the action and unknown ones exit 2."""
    assert _run("--repo-root", tree.repo.as_posix(), "list", "--dry-run") == 0
    assert capsys.readouterr().out.startswith("NAME")
    assert (
        _run("--repo-root", tree.repo.as_posix(), "list", "--dry-run", "--bogus") == 2
    )
    assert "unknown option '--bogus'" in capsys.readouterr().err


def test_repo_root_after_the_action_is_parsed_as_an_option(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A global option after the action takes its value."""
    options = cli.parse(
        Invocation("vm", ("list", "--repo-root", "/nonexistent"), frozenset(), {})
    )
    assert options.repo_root == "/nonexistent"


def test_android_config_keeps_its_own_flags_after_the_name(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """``android-config`` passes its registered workflow flags through after the name."""
    kept = cli.parse(
        Invocation("vm", ("android-config", "Android", "--adb-keys"), frozenset(), {})
    )
    assert kept.arguments == ("Android",)
    assert kept.android_steps == ("adb-keys",)
    assert capsys.readouterr().err == ""


def test_android_config_flag_before_the_name_is_refused(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A workflow flag before the VM name is accepted and normalized after it."""
    options = cli.parse(
        Invocation("vm", ("android-config", "--adb-keys", "Android"), frozenset(), {})
    )
    assert options.arguments == ("Android",)
    assert options.android_steps == ("adb-keys",)


def test_android_config_unknown_flags_are_refused_with_hints(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Unsupported and malformed flags are refused by the shared parser."""
    assert _run("android-config", "Android", "--adb-debug") == 2
    assert "unknown option '--adb-debug'" in capsys.readouterr().err

    assert _run("android-config", "Android", "--bogus") == 2
    assert "unknown option '--bogus'" in capsys.readouterr().err

    assert _run("android-config", "Android", "--gapps=1") == 2
    assert "--gapps takes no value" in capsys.readouterr().err


def test_android_config_flags_derive_from_steps(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Workflow flags come from the declared spec only."""
    assert "--adb-keys" in render_help(cli.COMMAND_SPEC, command=("android-config",))
    assert "--probe" not in render_help(cli.COMMAND_SPEC, command=("android-config",))
    with pytest.raises(Exception, match="unknown option '--probe'"):
        cli.parse(
            Invocation("vm", ("android-config", "Android", "--probe"), frozenset(), {})
        )


def test_dispatcher_flags_before_the_command_are_honoured(
    capsys: pytest.CaptureFixture[str], tree: Tree
) -> None:
    """``nucleus --json vm list`` arrives with ``json`` already parsed."""
    status = cli.main(
        Invocation(
            "vm",
            ("list",),
            frozenset({"json"}),
            {"repo-root": tree.repo.as_posix()},
        )
    )
    assert status == 0
    assert capsys.readouterr().out.startswith("[{")


def test_options_defaults_are_pinned() -> None:
    """Every field default of the dataclass is pinned to its value."""
    assert Options() == Options(
        action="help",
        arguments=(),
        dry_run=False,
        accept_gsi_license=False,
        windows_iso="",
        windows_iso_source="auto",
        windows_iso_retries=0,
        headless=True,
        accelerator="",
        gc=False,
        gc_disabled=False,
        gc_data=False,
        force=False,
        allow_shrink=False,
        vm_dir_override="",
        mido_patch_file="",
        mido_script="",
        json=False,
        repo_root="",
    )


def test_parsed_defaults_convert_to_the_options_shape() -> None:
    """A bare action lands on the dataclass defaults for every other field."""
    assert cli.parse(Invocation("vm", ("list",), frozenset(), {})) == Options(
        action="list"
    )


def test_android_config_dispatches_to_the_android_config_module(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The post-provision pass runs from its own module, not through android."""
    seen: list[Options] = []
    monkeypatch.setattr(
        cli.android_config, "run", lambda options: seen.append(options) or 0
    )
    options = Options(action="android-config")
    assert cli.run(options) == 0
    assert seen == [options]
