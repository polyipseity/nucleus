"""Tests for step 10: generated completions and the inventories they feed."""

import json
import shutil
from collections.abc import Mapping, Sequence
from pathlib import Path

import pytest

from nucleus.core.command import command_argv, command_driver
from nucleus.core.jsonio import JSON
from nucleus.core.process import Completed
from nucleus_check.checks import completions_fresh
from nucleus_check.registration import StepContext
from tests.src.nucleus_check.checks._steps import completed, make_context, stub_run

"""Public API of this test module (empty)."""
__all__ = ()

"""The header the fixture single completion file carries."""
_ZSH_HEADER = "#compdef nucleus\n# fixture generated file\n"

"""The profile carrying the single completer and the inventory it references."""
_PROFILE = """# --- BEGIN GENERATED completer flag inventory ---
$nucleusDemoFlags = @(
  '--help',
  '--flag'
)
# --- END GENERATED ---

Register-ArgumentCompleter -CommandName nucleus -ScriptBlock {
  $nucleusDemoFlags
}
"""


def _write_demo_command(
    root: Path,
    *,
    stdout: str = "",
    stderr: str = "",
    code: int = 0,
) -> Path:
    """Write the fixture ``nucleus_demo`` Python entry point and return its module."""
    text = (
        '"""Fixture demo command for the completion checks."""\n'
        "import sys\n"
        "\n\n"
        "def main(invocation: object) -> int:\n"
        '    """Print the configured output and return the configured exit code."""\n'
        "    del invocation\n"
        f"    sys.stdout.write({stdout!r})\n"
        f"    sys.stderr.write({stderr!r})\n"
        f"    return {code}\n"
    )
    return _write(root / "src/nucleus_demo/__init__.py", text)


@pytest.fixture(autouse=True)
def _plain_output(monkeypatch: pytest.MonkeyPatch) -> None:
    """Turn colour off so each assertion reads the line itself."""
    monkeypatch.setenv("NO_COLOR", "1")


@pytest.fixture(name="nix_available")
def fixture_nix_available(monkeypatch: pytest.MonkeyPatch) -> None:
    """Pin the availability probe to a host that has Nix.

    The build tests stub the child, so they need the probe to say yes whatever the
    host carries; a runner that runs the Python gates before installing Nix has
    none, and the step then records ``not_applicable`` instead of building.
    """
    monkeypatch.setattr(completions_fresh.shutil, "which", lambda _name: "/bin/nix")


def _write(path: Path, text: str) -> Path:
    """Write ``text`` to ``path`` and return the path."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _zsh_file(command: str = "demo", *body_lines: str) -> str:
    """Return a single completion fixture carrying one embedded command function."""
    lines = [
        *_ZSH_HEADER.splitlines(),
        f"_nucleus_{command}() {{",
        *(f"  {line}" for line in body_lines),
        "}",
    ]
    return "\n".join(lines) + "\n"


def _spec(flags: tuple[str, ...], windows: tuple[str, ...] = ()) -> JSON:
    """Return a spec with one app and the given POSIX and Windows flag spellings."""
    return {
        "apps": [
            {
                "name": "demo",
                "globalFlags": [{"long": flag} for flag in flags],
                "subcommands": [
                    {
                        "name": "run",
                        "flags": [
                            {"long": flag, "platforms": ["windows"]} for flag in windows
                        ],
                    }
                ],
            }
        ]
    }


def _tree(
    tmp_path: Path,
    *,
    flags: tuple[str, ...] = ("--help", "--flag"),
    windows: tuple[str, ...] = (),
) -> Path:
    """Write a whole fixture repository and return its root."""
    _write(
        tmp_path / "src/nucleus_check/completions/nucleus-apps.json",
        json.dumps({"$schema": "./nucleus-apps.schema.json", "commands": ["demo"]}),
    )
    _write(
        tmp_path / "src/nucleus_check/completions/nucleus-cli-spec.json",
        json.dumps(_spec(flags, windows)),
    )
    _write(tmp_path / "src/nucleus_check/completions/zsh/_nucleus", _zsh_file())
    _write(tmp_path / "src/nucleus_utils/shell/profile.ps1.in", _PROFILE)
    help_text = (
        "usage: demo " + " ".join(f"[{flag}]" for flag in (*flags, *windows)) + "\n"
    )
    _write_demo_command(tmp_path, stdout=help_text)
    _write(tmp_path / "wave/nucleus-apps-manifest.result", "status=ok\nout=\n")
    return tmp_path


def _context(tmp_path: Path) -> StepContext:
    """Return the step 10 context over ``tmp_path``."""
    return make_context(tmp_path, number=10)


def _lines(capsys: pytest.CaptureFixture[str]) -> tuple[list[str], list[str]]:
    """Return the stdout and stderr lines written so far."""
    captured = capsys.readouterr()
    return captured.out.splitlines(), captured.err.splitlines()


def _assert_live_announcements(err: list[str]) -> None:
    """Assert stderr carries only the live child's command and cwd announcements."""
    label = "check[10 Completions freshness (generated files match)]"
    assert len(err) == 2
    assert err[0].startswith(f"{label}: running ")
    assert err[1].startswith(f"{label}: cwd ")


def _app(entries: tuple[JSON, ...], index: int) -> Mapping[str, JSON]:
    """Return the spec app at ``index`` as an object, failing loudly when it is not."""
    body = completions_fresh._object(entries[index])
    if body is None:
        raise ValueError(f"spec app {index} is not a JSON object")
    return body


def test_a_fresh_tree_passes(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A matching zsh file, completer, inventory, help, and spec all pass."""
    context = _context(_tree(tmp_path))

    assert completions_fresh.run(context, ()) == 0

    out, err = _lines(capsys)
    _assert_live_announcements(err)
    assert (
        "check[10 Completions freshness (generated files match)]: nucleus app manifest matches its flake derivation."
        in out
    )
    assert (
        "check[10 Completions freshness (generated files match)]: gen-completions: check: all generated completion files "
        "match the tree." in out
    )
    assert any(
        line.startswith(
            "check[10 Completions freshness (generated files match)]: completions-fresh: "
            "nucleus_check.completions.generate --check:"
        )
        for line in out
    )
    assert (
        out[-1]
        == "check[10 Completions freshness (generated files match)]: completions freshness passed."
    )


def test_a_stale_generated_file_fails(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A checked-in zsh file that differs from its generated body fails the step."""
    root = _tree(tmp_path)
    _write(root / "src/nucleus_check/completions/zsh/_nucleus", "#compdef stale\n")
    stub_run(
        monkeypatch,
        completed(
            1, stderr="gen-completions: error: generated completions are stale\n"
        ),
    )

    assert completions_fresh.run(_context(root), ()) == 1

    _, err = _lines(capsys)
    assert (
        "check[10 Completions freshness (generated files match)]: error: generated completions are stale: regenerate "
        "with the nucleus_check.completions.generate module"
    ) in err


def test_a_missing_generated_file_fails(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A tree without the checked-in zsh file fails before any comparison."""
    root = _tree(tmp_path)
    (root / "src/nucleus_check/completions/zsh/_nucleus").unlink()

    assert completions_fresh.run(_context(root), ()) == 1

    _, err = _lines(capsys)
    assert (
        "check[10 Completions freshness (generated files match)]: error: missing zsh completion file "
        "src/nucleus_check/completions/zsh/_nucleus"
    ) in err
    assert not any("generated completions are stale" in line for line in err)


def test_a_failing_generator_is_reported(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A generator that exits non-zero is its own failure, not stale output."""
    root = _tree(tmp_path)
    stub_run(monkeypatch, completed(1, stderr="boom\n"))

    assert completions_fresh.run(_context(root), ()) == 1

    _, err = _lines(capsys)
    assert "check[10 Completions freshness (generated files match)]: boom" in err
    assert (
        "check[10 Completions freshness (generated files match)]: error: nucleus_check.completions.generate "
        "--check failed (exit 1): boom"
    ) in err
    assert not any("generated completions are stale" in line for line in err)


def test_a_generator_without_its_own_error_still_names_the_exit(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A generator that exits without a word still reports how it ended."""
    root = _tree(tmp_path)
    stub_run(monkeypatch, completed(3))

    assert completions_fresh.run(_context(root), ()) == 1

    _, err = _lines(capsys)
    assert (
        "check[10 Completions freshness (generated files match)]: error: nucleus_check.completions.generate "
        "--check failed (exit 3)"
    ) in err


def test_a_cached_ok_result_is_reused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A result step 03 already recorded answers the manifest question without nix."""
    context = _context(_tree(tmp_path))
    stub_run(monkeypatch)

    assert completions_fresh._manifest_matches(context) is True

    out, _ = _lines(capsys)
    assert any(line.endswith("(reused)") for line in out)


def test_a_cached_stale_result_fails(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A shared result that already found drift fails without rebuilding."""
    context = _context(_tree(tmp_path))
    _write(context.wave / "nucleus-apps-manifest.result", "status=stale\nout=\n")

    assert completions_fresh._manifest_matches(context) is False

    _, err = _lines(capsys)
    assert any(
        "src/nucleus_check/completions/nucleus-apps.json is stale" in line
        for line in err
    )


def test_a_cached_failed_build_fails(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A shared result that recorded a failed build fails without rebuilding."""
    context = _context(_tree(tmp_path))
    _write(context.wave / "nucleus-apps-manifest.result", "status=build_failed\n")

    assert completions_fresh._manifest_matches(context) is False

    _, err = _lines(capsys)
    assert any("failed to build ./src#nucleus-apps" in line for line in err)


def test_a_built_manifest_that_matches_passes(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    nix_available: None,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A store output equal to the committed manifest records an ``ok`` result."""
    context = _context(_tree(tmp_path))
    (context.wave / "nucleus-apps-manifest.result").unlink()
    built = _write(tmp_path / "store/nucleus-apps.json", _manifest_text())
    stub_run(monkeypatch, completed(stdout=f"{built}\n"))

    assert completions_fresh._manifest_matches(context) is True

    out, _ = _lines(capsys)
    assert any(line.endswith("(built)") for line in out)
    assert (
        (context.wave / "nucleus-apps-manifest.result")
        .read_text(encoding="utf-8")
        .startswith("status=ok")
    )


def test_a_built_manifest_that_differs_is_stale(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    nix_available: None,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A store output that differs from the committed manifest is drift."""
    context = _context(_tree(tmp_path))
    (context.wave / "nucleus-apps-manifest.result").unlink()
    built = _write(tmp_path / "store/nucleus-apps.json", "{}\n")
    stub_run(monkeypatch, completed(stdout=f"{built}\n"))

    assert completions_fresh._manifest_matches(context) is False

    _, err = _lines(capsys)
    assert any("is stale" in line for line in err)
    assert "status=stale" in (context.wave / "nucleus-apps-manifest.result").read_text(
        encoding="utf-8"
    )


def test_a_failing_build_is_reported(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    nix_available: None,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A non-zero nix build fails the phase and records ``build_failed``."""
    context = _context(_tree(tmp_path))
    (context.wave / "nucleus-apps-manifest.result").unlink()
    stub_run(monkeypatch, completed(1, stderr="nix: boom\n"))

    assert completions_fresh._manifest_matches(context) is False

    _, err = _lines(capsys)
    assert (
        "check[10 Completions freshness (generated files match)]: error: nix: boom"
        in err
    )
    assert any("failed to build ./src#nucleus-apps" in line for line in err)


def _manifest_text() -> str:
    """Return the bytes the fixture manifest holds."""
    return json.dumps({"$schema": "./nucleus-apps.schema.json", "commands": ["demo"]})


def test_a_missing_spec_names_the_path(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A tree without the CLI spec fails before any child runs."""
    assert completions_fresh.run(_context(tmp_path), ()) == 1

    _, err = _lines(capsys)
    assert err == [
        (
            "check[10 Completions freshness (generated files match)]: error: nucleus CLI spec not found: "
            f"{tmp_path / 'src' / 'nucleus_check' / 'completions' / 'nucleus-cli-spec.json'}"
        )
    ]


def test_a_spec_without_commands_fails(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """An empty spec command list cannot be checked and is reported."""
    root = _tree(tmp_path)
    _write(
        root / "src/nucleus_check/completions/nucleus-cli-spec.json",
        json.dumps({"apps": []}),
    )

    assert completions_fresh.run(_context(root), ()) == 1

    _, err = _lines(capsys)
    assert any("contains no commands" in line for line in err)


def test_spec_commands_are_independent_of_the_manifest(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The inventory check derives commands from the CLI spec, not the manifest."""
    root = _tree(tmp_path)
    _write(
        root / "src/nucleus_check/completions/nucleus-apps.json",
        json.dumps({"$schema": "./nucleus-apps.schema.json", "commands": ["nucleus"]}),
    )

    assert completions_fresh.run(_context(root), ()) == 0
    _, err = _lines(capsys)
    _assert_live_announcements(err)


def test_a_missing_zsh_file_is_reported(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A missing generated completion file is reported before the check runs."""
    root = _tree(tmp_path)
    (root / "src/nucleus_check/completions/zsh/_nucleus").unlink()

    assert completions_fresh._generated_matches(_context(root)) is False

    _, err = _lines(capsys)
    assert (
        "check[10 Completions freshness (generated files match)]: error: missing zsh completion file "
        "src/nucleus_check/completions/zsh/_nucleus" in err
    )


def test_a_missing_completer_is_reported(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The profile must carry the single nucleus completer entry."""
    root = _tree(tmp_path)
    _write(
        root / "src/nucleus_utils/shell/profile.ps1.in",
        "$nucleusDemoFlags = @('--help')\n",
    )

    assert completions_fresh._inventories(_context(root), ("demo",)) is False

    _, err = _lines(capsys)
    assert (
        "check[10 Completions freshness (generated files match)]: error: expected exactly one pwsh completer entry for nucleus "
        "in src/nucleus_utils/shell/profile.ps1.in, found 0" in err
    )


def test_a_duplicate_completer_is_reported(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Two nucleus completer entries fail the exactly-one requirement."""
    root = _tree(tmp_path)
    _write(
        root / "src/nucleus_utils/shell/profile.ps1.in",
        _PROFILE + "\nRegister-ArgumentCompleter -CommandName nucleus -ScriptBlock {\n"
        "  $nucleusDemoFlags\n"
        "}\n",
    )

    assert completions_fresh._inventories(_context(root), ("demo",)) is False

    _, err = _lines(capsys)
    assert (
        "check[10 Completions freshness (generated files match)]: error: expected exactly one pwsh completer entry for nucleus "
        "in src/nucleus_utils/shell/profile.ps1.in, found 2" in err
    )


def test_a_missing_flag_inventory_is_reported(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The completer's inventory must be defined, not only mentioned."""
    root = _tree(tmp_path)
    _write(
        root / "src/nucleus_utils/shell/profile.ps1.in",
        "Register-ArgumentCompleter -CommandName nucleus -ScriptBlock {\n"
        "  $nucleusDemoFlags\n"
        "}\n",
    )

    assert completions_fresh._inventories(_context(root), ("demo",)) is False

    _, err = _lines(capsys)
    assert (
        "check[10 Completions freshness (generated files match)]: error: missing pwsh flag inventory $nucleusDemoFlags for "
        "nucleus demo in src/nucleus_utils/shell/profile.ps1.in" in err
    )


def test_a_missing_flag_inventory_for_a_later_command_is_reported(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Every spec command needs its own flag inventory definition."""
    root = _tree(tmp_path)

    assert (
        completions_fresh._inventories(_context(root), ("demo", "demo-tool")) is False
    )

    _, err = _lines(capsys)
    assert (
        "check[10 Completions freshness (generated files match)]: error: missing pwsh flag inventory $nucleusDemoToolFlags "
        "for nucleus demo-tool in src/nucleus_utils/shell/profile.ps1.in" in err
    )


def test_a_referenced_inventory_nothing_defines_is_reported(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A completer naming an unemitted variable completes nothing."""
    root = _tree(tmp_path)
    _write(
        root / "src/nucleus_utils/shell/profile.ps1.in",
        _PROFILE + "\n$nucleusGhostFlags\n",
    )

    assert completions_fresh._inventories(_context(root), ("demo",)) is False

    _, err = _lines(capsys)
    assert (
        "check[10 Completions freshness (generated files match)]: error: profile.ps1.in references flag inventories nothing "
        "defines: $nucleusGhostFlags" in err
    )


def test_a_missing_root_flag_inventory_is_reported(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The root completer's flag inventory must be defined like every other one."""
    root = _tree(tmp_path)
    _write(
        root / "src/nucleus_utils/shell/profile.ps1.in",
        _PROFILE + "\n$nucleusRootFlags\n",
    )

    assert completions_fresh._inventories(_context(root), ("demo",)) is False

    _, err = _lines(capsys)
    assert (
        "check[10 Completions freshness (generated files match)]: error: profile.ps1.in references flag inventories nothing "
        "defines: $nucleusRootFlags" in err
    )


def test_the_pascal_spelling_covers_hyphens(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A hyphenated command maps to the CamelCase variable the generator emits."""
    root = _tree(tmp_path)
    _write(
        root / "src/nucleus_utils/shell/profile.ps1.in",
        _PROFILE + "\n$nucleusDemoToolFlags = @('--help')\n",
    )

    assert completions_fresh._inventories(_context(root), ("demo", "demo-tool")) is True
    assert _lines(capsys)[1] == []


def test_a_list_flag_missing_from_help_is_reported(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A ``--list-*`` the completion wires must exist in the live CLI's help."""
    root = _tree(tmp_path)
    _write(
        root / "src/nucleus_check/completions/zsh/_nucleus",
        _zsh_file("demo", "_call_program 'things' nucleus demo --list-things"),
    )

    assert completions_fresh._introspection(_context(root), ("demo",)) is False

    _, err = _lines(capsys)
    assert (
        "check[10 Completions freshness (generated files match)]: error: nucleus demo: completion wires --list-things but "
        "--help output lacks it" in err
    )


def test_help_that_exits_non_zero_is_reported(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """An introspection help run that fails names the app and its own error text."""
    root = _tree(tmp_path)
    _write(
        root / "src/nucleus_check/completions/zsh/_nucleus",
        _zsh_file("demo", "_call_program 'things' nucleus demo --list-things"),
    )
    _write_demo_command(root, stderr="boom\n", code=1)

    assert completions_fresh._introspection(_context(root), ("demo",)) is False

    _, err = _lines(capsys)
    assert (
        "check[10 Completions freshness (generated files match)]: error: nucleus demo: --help failed during introspection: boom"
        in err
    )


def test_a_zsh_file_without_call_program_is_skipped(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A static completion has no provider to introspect."""
    root = _tree(tmp_path)

    assert completions_fresh._introspection(_context(root), ("demo",)) is True
    assert _lines(capsys)[1] == []


def test_help_introspection_runs_the_checkout_packages(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The help probe names the checkout's packages instead of an installed module.

    WHY the shape matters: a store bundle carries its packages under its own
    ``src`` and puts that path on ``sys.path`` in its body, so a child started as
    ``-m nucleus`` cannot import the command there. This check passed in the
    checkout and failed only in the store bundle CI runs.
    """
    root = _tree(tmp_path)
    _write(
        root / "src/nucleus_check/completions/zsh/_nucleus",
        _zsh_file("demo", "_call_program 'things' nucleus demo --list-things"),
    )
    calls = stub_run(monkeypatch, completed(stdout="usage: demo [--list-things]\n"))

    assert completions_fresh._introspection(_context(root), ("demo",)) is True
    assert calls == [command_argv(root / "src", "demo", "--help")]
    assert calls[0][2] == command_driver()


def test_the_drift_help_runs_the_checkout_entry_point(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The drift help probe runs the checkout's Python entry point for the command."""
    root = _tree(tmp_path)
    calls = stub_run(monkeypatch, completed(stdout="usage: demo [--help] [--flag]\n"))

    assert completions_fresh._drift(_context(root)) is True
    assert calls == [command_argv(root / "src", "demo", "--help")]
    assert calls[0][2] == command_driver()


def test_a_failing_provider_command_is_reported(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A provider that exits non-zero names its status and the child's stderr.

    WHY the child's stderr: a Windows run reported only the command text, so the
    log named the probe and withheld the reason it failed.
    """
    root = _tree(tmp_path)
    _write(
        root / "src/nucleus_check/completions/zsh/_nucleus",
        _zsh_file("demo", "_call_program 'probe' nucleus demo --probe"),
    )
    stub_run(
        monkeypatch,
        completed(1, stdout="partial", stderr="ModuleNotFoundError: nucleus_demo\n"),
    )

    assert completions_fresh._providers(_context(root), ("demo",)) is False

    _, err = _lines(capsys)
    assert (
        "check[10 Completions freshness (generated files match)]: error: nucleus demo: completion provider command exited "
        "with status 1: nucleus demo --probe" in err
    )
    assert (
        "check[10 Completions freshness (generated files match)]: error: ModuleNotFoundError: nucleus_demo"
        in err
    )
    # WHY only stderr: a provider's stdout is the candidate list, not its reason.
    assert not any("partial" in line for line in err)


def test_a_nucleus_provider_runs_the_checkout_entry_point(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A leading ``nucleus <command>`` names the checkout, not an installed binary.

    WHY argv and not a shell: this repository forbids ``bash`` on Windows, where
    an MSYS run would also re-quote the interpreter path and the ``-c`` program.
    """
    root = _tree(tmp_path)
    _write(
        root / "src/nucleus_check/completions/zsh/_nucleus",
        _zsh_file("demo", "_call_program 'probe' nucleus demo --probe"),
    )
    calls = stub_run(monkeypatch, completed())

    assert completions_fresh._providers(_context(root), ("demo",)) is True
    assert calls == [command_argv(root / "src", "demo", "--probe")]


def test_the_repo_provider_rewrites_to_the_checkout_driver(tmp_path: Path) -> None:
    """Every argument after the command word survives, and none is left to PATH."""
    root = _tree(tmp_path)

    rewritten = completions_fresh._repo_provider(
        _context(root), ("nucleus", "demo", "--probe")
    )

    assert rewritten == command_argv(root / "src", "demo", "--probe")
    assert rewritten[3:] == (str(root / "src"), "demo", "--probe")
    assert rewritten[2] == command_driver()
    # WHY no ``-m``: a store bundle conveys its packages inside its own body, so a
    # child that asks the interpreter for an importable module fails there.
    assert "-m" not in rewritten


def test_the_repo_provider_keeps_a_command_without_arguments(tmp_path: Path) -> None:
    """A bare ``nucleus <command>`` has no arguments to append."""
    root = _tree(tmp_path)

    rewritten = completions_fresh._repo_provider(_context(root), ("nucleus", "demo"))

    assert rewritten == command_argv(root / "src", "demo")
    assert rewritten[3:] == (str(root / "src"), "demo")


def test_a_provider_naming_another_program_is_left_alone(tmp_path: Path) -> None:
    """Only a leading ``nucleus <command>`` is the checkout's; anything else runs as written."""
    root = _tree(tmp_path)

    assert completions_fresh._repo_provider(_context(root), ("git", "rev-parse")) == (
        "git",
        "rev-parse",
    )
    assert completions_fresh._repo_provider(_context(root), ("nucleus",)) == (
        "nucleus",
    )


def test_a_context_dependent_provider_without_a_service_is_skipped(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """No service with endpoints means no concrete value to substitute."""
    root = _tree(tmp_path)
    _write(
        root / "src/nucleus_check/completions/zsh/_nucleus",
        _zsh_file(
            "demo",
            "_call_program 'endpoints' nucleus demo endpoint --list-endpoints \"$words[2]\"",
        ),
    )
    stub_run(monkeypatch, completed(1, stderr="no services"))

    assert completions_fresh._providers(_context(root), ("demo",)) is True

    out, err = _lines(capsys)
    assert err == []
    assert any(
        "nucleus demo: skipped provider (no service answers --list-endpoints)" in line
        for line in out
    )


def test_a_provider_with_no_concrete_words_value_is_named(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A provider the step cannot substitute a word for is skipped in the open."""
    root = _tree(tmp_path)
    _write(
        root / "src/nucleus_check/completions/zsh/_nucleus",
        _zsh_file("demo", "_call_program 'logs' nucleus demo logs \"$words[2]\""),
    )

    assert completions_fresh._providers(_context(root), ("demo",)) is True

    out, err = _lines(capsys)
    assert err == []
    assert any(
        "nucleus demo: skipped provider (no concrete $words value)" in line
        for line in out
    )


def test_the_endpoint_provider_gets_a_concrete_service(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The first service that answers ``--list-endpoints`` replaces ``$words[2]``."""
    root = _tree(tmp_path)
    _write(
        root / "src/nucleus_check/completions/zsh/_nucleus",
        _zsh_file(
            "demo",
            "_call_program 'endpoints' nucleus demo endpoint --list-endpoints \"$words[2]\"",
        ),
    )

    # The listing, the endpoint probe, then the provider itself.
    calls = stub_run(monkeypatch, completed(stdout="alpha\n"), completed(), completed())

    assert completions_fresh._providers(_context(root), ("demo",)) is True
    assert calls[0] == command_argv(root / "src", "svc", "--list-services")
    assert calls[1] == command_argv(
        root / "src", "svc", "endpoint", "--list-endpoints", "alpha"
    )
    assert calls[2] == command_argv(
        root / "src", "demo", "endpoint", "--list-endpoints", "alpha"
    )


def test_a_piped_provider_runs_each_stage_as_argv(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A provider piped into ``jq`` runs as two argv stages, the first feeding the second.

    WHY no shell: the probe has to behave the same on all three hosts, and this
    repository forbids ``bash`` on Windows. Every stage's status is checked,
    which is stricter than a shell pipeline's last-stage status.
    """
    root = _tree(tmp_path)
    _write(
        root / "src/nucleus_check/completions/zsh/_nucleus",
        _zsh_file(
            "demo", "_call_program 'keys' nucleus demo list --json | jq -r 'keys[]'"
        ),
    )
    options: list[dict[str, Mapping[str, str] | Path | str | float | bool | None]] = []
    calls = stub_run(
        monkeypatch, completed(stdout='{"a":1}\n'), completed(), options=options
    )

    assert completions_fresh._providers(_context(root), ("demo",)) is True
    assert calls == [
        command_argv(root / "src", "demo", "list", "--json"),
        ("jq", "-r", "keys[]"),
    ]
    assert options[0]["input"] is None
    assert options[1]["input"] == '{"a":1}\n'


def test_a_provider_with_shell_redirection_is_reported(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A provider no argv can express fails in the open.

    WHY an error and not a skip: a skip would leave that provider unprobed while
    the phase still read as a clean check of it.
    """
    root = _tree(tmp_path)
    _write(
        root / "src/nucleus_check/completions/zsh/_nucleus",
        _zsh_file("demo", "_call_program 'probe' nucleus demo --probe 2>/dev/null"),
    )

    assert completions_fresh._providers(_context(root), ("demo",)) is False

    _, err = _lines(capsys)
    assert (
        "check[10 Completions freshness (generated files match)]: error: nucleus demo: completion provider command cannot "
        "be run without a shell: nucleus demo --probe 2>/dev/null" in err
    )


def test_help_flag_only_in_help_is_reported(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A flag the Python help advertises and the spec omits is drift."""
    root = _tree(tmp_path)
    _write_demo_command(root, stdout="usage: demo [--help] [--flag] [--extra]\n")

    assert completions_fresh._drift(_context(root)) is False

    _, err = _lines(capsys)
    assert (
        "check[10 Completions freshness (generated files match)]: error: demo: help flag --extra missing from spec"
        in err
    )
    assert (
        "check[10 Completions freshness (generated files match)]: error: help/spec drift detected"
        in err
    )


def test_a_help_flag_named_help_is_still_checked_against_the_spec(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """``--help`` is reported like any other help flag when the spec omits it."""
    root = _tree(tmp_path, flags=("--flag",))
    _write_demo_command(root, stdout="usage: demo [--help] [--flag]\n")

    assert completions_fresh._drift(_context(root)) is False

    _, err = _lines(capsys)
    assert (
        "check[10 Completions freshness (generated files match)]: error: demo: help flag --help missing from spec"
        in err
    )
    assert (
        "check[10 Completions freshness (generated files match)]: error: help/spec drift detected"
        in err
    )


def test_the_help_extractor_reads_usage_groups_and_option_lines() -> None:
    """Both ``usage:`` bracket groups and an indented option table count."""
    text = (
        "usage: demo [--help] [--config[=PATH]]\n"
        "  -n, --dry-run\n"
        "not a flag line with --ignored\n"
    )

    assert completions_fresh._extract_long_flags(text) == {
        "--help",
        "--config",
        "--dry-run",
    }


def test_spec_flag_missing_from_help_is_reported(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A flag the spec declares and the help omits is drift."""
    root = _tree(tmp_path)
    _write_demo_command(root, stdout="usage: demo [--help]\n")

    assert completions_fresh._drift(_context(root)) is False

    _, err = _lines(capsys)
    assert (
        "check[10 Completions freshness (generated files match)]: error: demo: spec flag --flag missing from help"
        in err
    )


def test_a_platform_scoped_spec_flag_is_required_in_the_python_help(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A Windows-only spec flag must still be advertised by the Python entry point."""
    root = _tree(tmp_path, windows=("--windows-only",))
    _write_demo_command(root, stdout="usage: demo [--help] [--flag]\n")

    assert completions_fresh._drift(_context(root)) is False

    _, err = _lines(capsys)
    assert (
        "check[10 Completions freshness (generated files match)]: error: demo: spec flag --windows-only missing from help"
        in err
    )


def test_platform_apply_help_checks_each_platform_source(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Apply flags are checked against POSIX and Windows help separately."""
    root = tmp_path / "repo"
    (root / "src/nucleus_apply").mkdir(parents=True)
    context = _context(root)
    calls: list[tuple[str, str, tuple[str, ...]]] = []

    def fake_help(
        context: StepContext,
        name: str,
        platform: str,
        path: tuple[str, ...],
    ) -> Completed:
        """Return the fixture help text for each platform."""
        del context
        calls.append((name, platform, path))
        flags = "--windows-only" if platform == "windows" else "--posix-only"
        return completed(0, stdout=f"usage: nucleus apply [--shared] [{flags}]\n")

    monkeypatch.setattr(completions_fresh, "_help_result", fake_help)
    app = completions_fresh._object(
        {
            "name": "apply",
            "globalFlags": [
                {"long": "--shared"},
                {"long": "--posix-only", "platforms": ["posix"]},
                {"long": "--windows-only", "platforms": ["windows"]},
            ],
            "subcommands": [],
        }
    )
    assert app is not None
    assert completions_fresh._app_drift(context, "apply", app) == []
    assert calls == [("apply", "posix", ()), ("apply", "windows", ())]


def test_windows_apply_help_missing_flag_is_reported(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A Windows-only flag absent from Windows help is a drift error."""
    root = tmp_path / "repo"
    (root / "src/nucleus_apply").mkdir(parents=True)
    context = _context(root)

    def fake_help(
        context: StepContext,
        name: str,
        platform: str,
        path: tuple[str, ...],
    ) -> Completed:
        """Return POSIX help or Windows help missing its exclusive flag."""
        del context, name, path
        if platform == "windows":
            return completed(0, stdout="usage: nucleus apply [--shared]\n")
        return completed(0, stdout="usage: nucleus apply [--shared] [--posix-only]\n")

    monkeypatch.setattr(completions_fresh, "_help_result", fake_help)
    app = completions_fresh._object(
        {
            "name": "apply",
            "globalFlags": [
                {"long": "--shared"},
                {"long": "--posix-only", "platforms": ["posix"]},
                {"long": "--windows-only", "platforms": ["windows"]},
            ],
            "subcommands": [],
        }
    )
    assert app is not None
    assert completions_fresh._app_drift(context, "apply", app) == [
        "apply: spec flag --windows-only missing from help"
    ]


def test_posix_apply_help_advertising_windows_only_flag_is_reported(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A Windows-only flag advertised by POSIX apply help is a drift error."""
    root = tmp_path / "repo"
    (root / "src/nucleus_apply").mkdir(parents=True)
    context = _context(root)

    def fake_help(
        context: StepContext,
        name: str,
        platform: str,
        path: tuple[str, ...],
    ) -> Completed:
        """Return POSIX help leaking a Windows flag and normal Windows help."""
        del context, name, path
        if platform == "windows":
            return completed(
                0, stdout="usage: nucleus apply [--shared] [--windows-only]\n"
            )
        return completed(
            0,
            stdout=(
                "usage: nucleus apply [--shared] [--posix-only] [--windows-only]\n"
            ),
        )

    monkeypatch.setattr(completions_fresh, "_help_result", fake_help)
    app = completions_fresh._object(
        {
            "name": "apply",
            "globalFlags": [
                {"long": "--shared"},
                {"long": "--posix-only", "platforms": ["posix"]},
                {"long": "--windows-only", "platforms": ["windows"]},
            ],
            "subcommands": [],
        }
    )
    assert app is not None
    assert completions_fresh._app_drift(context, "apply", app) == [
        "apply: help flag --windows-only missing from spec"
    ]


def test_windows_apply_help_uses_the_windows_entry_module(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The Windows apply help probe imports ``nucleus_windows.entry``."""
    observed: list[tuple[str, ...]] = []

    def fake_hidden(context: StepContext, argv: Sequence[str]) -> Completed:
        """Record the argv and answer with an empty completed child."""
        del context
        observed.append(tuple(argv))
        return completed(0)

    monkeypatch.setattr(completions_fresh, "_hidden", fake_hidden)
    completions_fresh._help_result(_context(tmp_path), "apply", "windows", ())
    assert observed
    assert "nucleus_windows.entry" in observed[0]
    assert observed[0][5:] == ("apply", "--help")


def _write_nested_spec(root: Path, subcommands: list[dict[str, object]]) -> None:
    """Replace the fixture spec with one carrying nested subcommand flags."""
    document = {
        "apps": [
            {
                "name": "demo",
                "globalFlags": [{"long": "--help"}, {"long": "--flag"}],
                "subcommands": subcommands,
            }
        ]
    }
    _write(
        root / "src/nucleus_check/completions/nucleus-cli-spec.json",
        json.dumps(document),
    )


def test_nested_subcommand_flags_are_checked_against_their_own_help(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Subcommand-only apply flags are checked against each nested help."""
    root = _tree(tmp_path)
    _write_nested_spec(
        root,
        [
            {
                "name": "status",
                "flags": [{"long": "--history"}, {"long": "--json"}],
            },
            {
                "name": "record",
                "flags": [{"long": "--phase"}, {"long": "--result"}],
            },
            {
                "name": "health-check",
                "flags": [
                    {"long": "--log-health"},
                    {"long": "--no-secret-health"},
                    {"long": "--no-store-audit"},
                    {"long": "--secret-health"},
                ],
            },
        ],
    )
    calls = stub_run(
        monkeypatch,
        completed(stdout="usage: demo [--help] [--flag]\n"),
        completed(stdout="usage: demo status [--help] [--history] [--json]\n"),
        completed(stdout="usage: demo record [--help] [--phase] [--result]\n"),
        completed(
            stdout=(
                "usage: demo health-check [--help] [--log-health] "
                "[--no-secret-health] [--no-store-audit] [--secret-health]\n"
            )
        ),
    )

    assert completions_fresh._drift(_context(root)) is True
    assert calls == [
        command_argv(root / "src", "demo", "--help"),
        command_argv(root / "src", "demo", "status", "--help"),
        command_argv(root / "src", "demo", "record", "--help"),
        command_argv(root / "src", "demo", "health-check", "--help"),
    ]


def test_a_nested_subcommand_flag_missing_from_its_own_help_is_reported(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A nested spec flag omitted by its owning help is drift."""
    root = _tree(tmp_path)
    _write_nested_spec(
        root,
        [
            {
                "name": "status",
                "flags": [{"long": "--history"}, {"long": "--json"}],
            }
        ],
    )
    calls = stub_run(
        monkeypatch,
        completed(stdout="usage: demo [--help] [--flag]\n"),
        completed(stdout="usage: demo status [--help] [--history]\n"),
    )

    assert completions_fresh._drift(_context(root)) is False
    _, err = _lines(capsys)
    assert (
        "check[10 Completions freshness (generated files match)]: error: demo: spec flag --json missing from help"
        in err
    )
    assert calls == [
        command_argv(root / "src", "demo", "--help"),
        command_argv(root / "src", "demo", "status", "--help"),
    ]


def test_a_nested_help_failure_names_the_nested_command(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A failing nested help probe reports its path and own error text."""
    root = _tree(tmp_path)
    _write_nested_spec(
        root,
        [{"name": "status", "flags": [{"long": "--history"}]}],
    )
    stub_run(
        monkeypatch,
        completed(stdout="usage: demo [--help] [--flag]\n"),
        completed(returncode=1, stderr="boom\n"),
    )

    assert completions_fresh._drift(_context(root)) is False
    _, err = _lines(capsys)
    assert (
        "check[10 Completions freshness (generated files match)]: error: demo status: --help failed through the python entry point: boom"
        in err
    )


def test_a_platform_scoped_spec_flag_counts_for_its_own_platform() -> None:
    """``platforms`` includes the flag on that platform and excludes it elsewhere."""
    app = completions_fresh._object(_spec(("--help",), ("--windows-only",)))
    assert app is not None
    entries = completions_fresh._array(app.get("apps"))
    assert completions_fresh._spec_flags(_app(entries, 0), "posix") == {"--help"}
    assert completions_fresh._spec_flags(_app(entries, 0), "windows") == {
        "--help",
        "--windows-only",
    }


def test_a_help_source_that_fails_is_reported(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A failing help run reports its own text from the Python entry point."""
    root = _tree(tmp_path)
    _write_demo_command(root, stderr="boom\n", code=1)

    assert completions_fresh._drift(_context(root)) is False

    _, err = _lines(capsys)
    assert (
        "check[10 Completions freshness (generated files match)]: error: demo: --help failed through the python entry "
        "point: boom" in err
    )


def test_a_help_source_that_fails_without_stderr_names_the_entry_point(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A silent failing help run still reports which entry point failed."""
    root = _tree(tmp_path)
    _write_demo_command(root, code=1)

    assert completions_fresh._drift(_context(root)) is False

    _, err = _lines(capsys)
    assert (
        "check[10 Completions freshness (generated files match)]: error: demo: --help failed through the python entry point"
        in err
    )


def test_a_missing_help_source_is_reported(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """With no Python package, there is no help source to ask."""
    root = _tree(tmp_path)
    shutil.rmtree(root / "src" / "nucleus_demo")

    assert completions_fresh._drift(_context(root)) is False

    _, err = _lines(capsys)
    assert (
        "check[10 Completions freshness (generated files match)]: error: demo: help source not found: no src/nucleus_demo"
        in err
    )


def test_a_host_without_nix_reports_the_manifest_check_as_skipped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Windows has no Nix, so the derivation cannot be built and the phase says so."""
    context = _context(_tree(tmp_path))
    (context.wave / "nucleus-apps-manifest.result").unlink()
    monkeypatch.setattr(completions_fresh.shutil, "which", lambda _name: None)
    stub_run(monkeypatch)

    assert completions_fresh._manifest_matches(context) is True

    out, err = _lines(capsys)
    assert err == []
    assert any(
        line.endswith(
            "nucleus app manifest freshness not checked: Nix is unavailable on this host"
        )
        for line in out
    )


@pytest.mark.parametrize("phase", ("_introspection", "_providers"))
def test_a_missing_command_function_is_reported(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    phase: str,
) -> None:
    """Each phase rejects a generated file that lacks the command's function."""
    root = _tree(tmp_path)
    _write(
        root / "src/nucleus_check/completions/zsh/_nucleus",
        _zsh_file("other", "_call_program 'probe' nucleus demo --probe"),
    )

    check = getattr(completions_fresh, phase)
    assert check(_context(root), ("demo",)) is False

    _, err = _lines(capsys)
    assert (
        "check[10 Completions freshness (generated files match)]: error: completion file lacks a function for nucleus demo: "
        f"{root / 'src' / 'nucleus_check' / 'completions' / 'zsh' / '_nucleus'}" in err
    )


@pytest.mark.parametrize("phase", ("_introspection", "_providers"))
def test_a_truncated_command_function_is_reported(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    phase: str,
) -> None:
    """Each phase rejects a command function with no closing brace."""
    root = _tree(tmp_path)
    _write(
        root / "src/nucleus_check/completions/zsh/_nucleus",
        _ZSH_HEADER
        + "_nucleus_demo() {\n  _call_program 'probe' nucleus demo --probe\n",
    )

    check = getattr(completions_fresh, phase)
    assert check(_context(root), ("demo",)) is False

    _, err = _lines(capsys)
    assert (
        "check[10 Completions freshness (generated files match)]: error: completion file lacks a function for nucleus demo: "
        f"{root / 'src' / 'nucleus_check' / 'completions' / 'zsh' / '_nucleus'}" in err
    )
