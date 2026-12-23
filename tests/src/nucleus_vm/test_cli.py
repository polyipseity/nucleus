"""Parse and dispatch tests for the ``nucleus vm`` entry point."""

from pathlib import Path

import pytest

from nucleus import Invocation
from nucleus_vm import android_config, cli, usage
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
    """``--help`` prints the 66-line contract, on stdout alone."""
    assert _run("--help") == 0
    captured = capsys.readouterr()
    assert captured.out == usage.TEXT
    assert len(captured.out.splitlines()) == 66
    assert captured.err == ""
    assert _run("-h") == 0
    assert capsys.readouterr().out == usage.TEXT


def test_unsupported_argument_reports_it_and_repeats_the_usage(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """An unsupported argument writes an error line followed by the usage."""
    assert _run("--nope") == 1
    captured = capsys.readouterr()
    assert captured.err == ("vm: error: unsupported argument '--nope'\n" + usage.TEXT)
    assert captured.out == ""


def test_missing_action_names_every_action(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A bare line names the whole action set and repeats the usage."""
    assert _run() == 1
    captured = capsys.readouterr()
    assert captured.err.startswith("vm: error: missing action (setup, sync, ")
    assert captured.err.endswith(usage.TEXT)


def test_invalid_windows_iso_source_is_refused_before_any_dispatch(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The source is validated once, naming the invalid value without the usage."""
    assert _run("--windows-iso-source", "floppy", "list") == 1
    assert capsys.readouterr().err == (
        "vm: error: invalid --windows-iso-source value: floppy; "
        "expected one of: auto, url, mido\n"
    )


def test_invalid_windows_iso_retries_is_refused(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A retry count must be a non-negative integer."""
    assert _run("--windows-iso-retries", "-1", "list") == 1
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


def test_flag_after_the_action_is_folded_in_and_an_unknown_one_warns(
    capsys: pytest.CaptureFixture[str], tree: Tree
) -> None:
    """The second pass folds known flags and only warns about the rest."""
    assert (
        _run("--repo-root", tree.repo.as_posix(), "list", "--dry-run", "--bogus") == 0
    )
    captured = capsys.readouterr()
    assert "vm: warning: ignoring unknown flag after subcommand: --bogus" in (
        captured.err
    )
    assert captured.out.startswith("NAME")


def test_repo_root_after_the_action_is_a_positional(
    capsys: pytest.CaptureFixture[str], tree: Tree, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Only leading flags take values; after the action the value is positional."""
    monkeypatch.setenv("NUCLEUS_REPO_ROOT", tree.repo.as_posix())
    assert _run("list", "--repo-root", "/nonexistent") == 0
    captured = capsys.readouterr()
    assert "ignoring unknown flag after subcommand: --repo-root" in captured.err
    assert captured.out.startswith("NAME")


def test_android_config_keeps_its_own_flags_after_the_name(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """``android-config`` passes its registered workflow flags through after the name."""
    kept = cli.parse(
        Invocation("vm", ("android-config", "Android", "--adb-keys"), frozenset(), {})
    )
    assert kept.arguments == ("Android", "--adb-keys")
    assert capsys.readouterr().err == ""


def test_android_config_flag_before_the_name_is_refused(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A workflow flag before the VM name is a malformed invocation."""
    assert _run("android-config", "--adb-keys", "Android") == 1
    err = capsys.readouterr().err
    assert "vm: error: android-config flags must follow the VM name: --adb-keys" in err
    assert err.endswith(usage.TEXT)


def test_android_config_unknown_flags_are_refused_with_hints(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Near-miss and unsupported flags reach the refusal on the CLI path."""
    assert _run("android-config", "Android", "--adb-debug") == 1
    err = capsys.readouterr().err
    assert "vm: error: unknown flag: --adb-debug (did you mean --adb-keys?)" in err

    assert _run("android-config", "Android", "--bogus") == 1
    err = capsys.readouterr().err
    assert "vm: error: unsupported flag: --bogus" in err

    assert _run("android-config", "Android", "--gapps=1") == 1
    err = capsys.readouterr().err
    assert "vm: error: unsupported flag: --gapps=1" in err


def test_android_config_flags_derive_from_steps(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The CLI pass-through follows ``android_config.STEPS`` alone."""
    monkeypatch.setattr(
        android_config, "STEPS", (*android_config.STEPS, ("--probe", "probe"))
    )
    parsed = cli.parse(
        Invocation("vm", ("android-config", "Android", "--probe"), frozenset(), {})
    )
    assert parsed.arguments == ("Android", "--probe")
    assert capsys.readouterr().err == ""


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


def test_parser_defaults_pin_every_field() -> None:
    """The parser's initial table keeps the two parse shapes ``_finish`` converts."""
    assert cli._defaults() == {
        "action": "",
        "dry_run": False,
        "accept_gsi_license": False,
        "windows_iso": "",
        "windows_iso_source": "auto",
        "windows_iso_retries": "0",
        "headless": True,
        "accelerator": "",
        "gc": False,
        "gc_disabled": False,
        "gc_data": False,
        "force": False,
        "allow_shrink": False,
        "vm_dir_override": "",
        "mido_patch_file": "",
        "mido_script": "",
        "json": False,
        "repo_root": "",
    }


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
