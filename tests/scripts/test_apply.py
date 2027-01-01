"""The live apply launcher runs the checkout's own command through locked uv.

``scripts/apply.py`` is the entry point on a live checkout. The test loads it by
path so the subprocess it would start is replaced and the real checkout is never
touched.
"""

import importlib
import importlib.util
import os
import sys
import threading
import time
from collections.abc import Mapping, Sequence
from pathlib import Path
from types import ModuleType

import pytest

from nucleus.core import process, space, stream, sudo

"""Public API of this test module (empty)."""
__all__ = ()

"""The launcher under test, whose path cannot be imported by module name."""
_APPLY_PATH = Path(__file__).resolve().parents[2] / "scripts" / "apply.py"

"""The platform-only module unavailable when forcing ``win32`` on a POSIX host."""
_WINREG_MODULE = "winreg"


@pytest.fixture(scope="module", name="launcher")
def fixture_launcher() -> ModuleType:
    """Return the launcher loaded from its path, without running its entry."""
    spec = importlib.util.spec_from_file_location("apply_entry", _APPLY_PATH)
    if spec is None or spec.loader is None:
        raise ImportError(f"the apply launcher cannot be loaded: {_APPLY_PATH}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(name="captured")
def fixture_captured(
    monkeypatch: pytest.MonkeyPatch,
) -> list[tuple[tuple[str, ...], Mapping[str, str], Mapping[str, object]]]:
    """Record the child command, environment, and options and answer failure."""
    runs: list[tuple[tuple[str, ...], Mapping[str, str], Mapping[str, object]]] = []

    def fake_run(cmd: Sequence[str], **options: object) -> process.Completed:
        """Record one child run and answer with a non-zero exit code."""
        env = options.get("env")
        if not isinstance(env, Mapping):
            raise TypeError("the launcher must hand the child an environment")
        runs.append((tuple(cmd), env, options))
        return process.Completed(argv=tuple(cmd), returncode=3, stdout="", stderr="")

    monkeypatch.setattr(stream, "run", fake_run)
    return runs


def test_main_runs_the_checkout_apply_through_locked_uv(
    launcher: ModuleType,
    captured: list[tuple[tuple[str, ...], Mapping[str, str], Mapping[str, object]]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The launcher forwards argv unchanged and returns the child exit code."""
    monkeypatch.setenv("VIRTUAL_ENV", "/stale/venv")
    monkeypatch.setenv("NUCLEUS_KEEP_ME", "kept")

    assert launcher.main(("status", "--json")) == 3

    command, environment, options = captured[-1]
    root = Path(__file__).resolve().parents[2]
    assert command == (
        "uv",
        "run",
        "--locked",
        "--project",
        str(root),
        "python",
        "-c",
        launcher._DRIVER,
        str(root / "src"),
        "apply",
        "status",
        "--json",
    )
    assert "nix" not in command
    assert "from nucleus.store import main" in launcher._DRIVER
    assert "sys.path.insert(0, sys.argv[1])" in launcher._DRIVER
    assert options["unset_env"] == ("VIRTUAL_ENV",)
    assert environment["NUCLEUS_KEEP_ME"] == "kept"
    assert options == {
        "display": stream.Display.LIVE,
        "label": "apply",
        "env": environment,
        "unset_env": ("VIRTUAL_ENV",),
        "stdio": stream.Stdio.INHERIT,
        "check": False,
    }


@pytest.mark.parametrize(
    ("platform", "args", "usage_name", "command"),
    (
        ("darwin", ("--help",), "nucleus_apply/usage.txt", ()),
        ("darwin", ("-h",), "nucleus_apply/usage.txt", ()),
        ("darwin", ("status", "--help"), "nucleus_apply/usage.txt", ("status",)),
        (
            "darwin",
            ("--min-free-bytes", "0", "status", "--help"),
            "nucleus_apply/usage.txt",
            ("status",),
        ),
        (
            "darwin",
            ("health-check", "-h"),
            "nucleus_apply/usage.txt",
            ("health-check",),
        ),
        ("win32", ("--help",), "nucleus_windows/apply-usage.txt", ()),
        ("win32", ("-h",), "nucleus_windows/apply-usage.txt", ()),
        (
            "win32",
            ("--user", "admin", "status", "--help"),
            "nucleus_windows/apply-usage.txt",
            ("status",),
        ),
        (
            "win32",
            ("--config-file", "host.yml", "status", "--help"),
            "nucleus_windows/apply-usage.txt",
            ("status",),
        ),
    ),
)
def test_main_prints_usage_for_apply_help_without_uv(
    launcher: ModuleType,
    captured: list[tuple[tuple[str, ...], Mapping[str, str], Mapping[str, object]]],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    platform: str,
    args: tuple[str, ...],
    usage_name: str,
    command: tuple[str, ...],
) -> None:
    """The launcher prints the shared apply usage for help requests and starts no uv command."""
    forced_on_posix = platform == "win32" and sys.platform != "win32"
    monkeypatch.setattr(sys, "platform", platform)
    if forced_on_posix:
        monkeypatch.setitem(sys.modules, _WINREG_MODULE, ModuleType(_WINREG_MODULE))

    assert launcher.main(args) == 0

    output = capsys.readouterr()
    root = Path(__file__).resolve().parents[2]
    module = (
        importlib.import_module("nucleus_windows.apply")
        if platform == "win32"
        else importlib.import_module("nucleus_apply.cli")
    )
    help_spec = (
        importlib.import_module("nucleus_apply.cli").COMMAND_SPEC
        if platform == "win32" and command == ("status",)
        else module.COMMAND_SPEC
    )
    usage = (
        (root / "src" / usage_name)
        .read_text(encoding="utf-8")
        .replace("{min_free_bytes}", str(space.minimum(space.load())))
        if not command
        else importlib.import_module("nucleus.core.cli").render_help(
            help_spec, command=command
        )
    )
    assert output.out == usage
    assert output.err == ""
    if not command:
        assert "Stream child lines live; --verbose alone selects all phases." in (
            output.out
        )
    assert captured == []


def test_main_leading_noninteractive_is_consumed_and_marks_the_child_env(
    launcher: ModuleType,
    captured: list[tuple[tuple[str, ...], Mapping[str, str], Mapping[str, object]]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The leading flag is removed from apply argv and sets only the child marker."""
    monkeypatch.setenv("VIRTUAL_ENV", "/stale/venv")
    monkeypatch.delenv(sudo.NONINTERACTIVE_ENV, raising=False)

    assert launcher.main(("--non-interactive", "status", "--json")) == 3

    command, environment, options = captured[-1]
    root = Path(__file__).resolve().parents[2]
    assert command == (
        "uv",
        "run",
        "--locked",
        "--project",
        str(root),
        "python",
        "-c",
        launcher._DRIVER,
        str(root / "src"),
        "apply",
        "status",
        "--json",
    )
    assert "--non-interactive" not in command
    assert options["unset_env"] == ("VIRTUAL_ENV",)
    assert environment[sudo.NONINTERACTIVE_ENV] == "1"
    assert sudo.NONINTERACTIVE_ENV not in os.environ
    assert options["stdio"] is stream.Stdio.INHERIT


def test_main_noninteractive_help_prints_usage_and_launcher_line_without_uv(
    launcher: ModuleType,
    captured: list[tuple[tuple[str, ...], Mapping[str, str], Mapping[str, object]]],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Launcher help appends its strict-mode line and never mutates the environment."""
    monkeypatch.delenv(sudo.NONINTERACTIVE_ENV, raising=False)

    assert launcher.main(("--non-interactive", "--help")) == 0

    output = capsys.readouterr()
    root = Path(__file__).resolve().parents[2]
    usage = (
        (
            root / "src" / "nucleus_windows" / "apply-usage.txt"
            if sys.platform == "win32"
            else root / "src" / "nucleus_apply" / "usage.txt"
        )
        .read_text(encoding="utf-8")
        .replace("{min_free_bytes}", str(space.minimum(space.load())))
    )
    launcher_line = (
        "  --non-interactive  Forbid privilege prompts "
        "(equivalent to NUCLEUS_NONINTERACTIVE=1).\n"
    )
    assert output.out == usage + launcher_line
    assert output.err == ""
    assert sudo.NONINTERACTIVE_ENV not in os.environ
    assert captured == []


def test_main_noninteractive_after_an_apply_argument_exits_usage(
    launcher: ModuleType,
    captured: list[tuple[tuple[str, ...], Mapping[str, str], Mapping[str, object]]],
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The launcher-only flag is accepted only before every apply argument."""
    assert launcher.main(("status", "--non-interactive")) == 2
    assert "apply: error: unknown option '--non-interactive'\n" in (
        capsys.readouterr().err
    )
    assert captured == []


def test_main_on_windows_prints_status_help_without_uv(
    launcher: ModuleType,
    captured: list[tuple[tuple[str, ...], Mapping[str, str], Mapping[str, object]]],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """On Windows the status help form renders the shared nested help."""
    forced_on_posix = sys.platform != "win32"
    monkeypatch.setattr(sys, "platform", "win32")
    if forced_on_posix:
        monkeypatch.setitem(sys.modules, _WINREG_MODULE, ModuleType(_WINREG_MODULE))
    for arguments in (("status", "--help"), ("status", "--history", "2", "--help")):
        assert launcher.main(arguments) == 0
        out = capsys.readouterr().out
        assert "usage: nucleus apply status" in out
        assert captured == []


def test_scripts_apply_and_prek_child_output_streams(
    launcher: ModuleType,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The apply launcher and prek hook stream their child output live."""
    hook_path = _APPLY_PATH.with_name("prek_hooks.py")
    spec = importlib.util.spec_from_file_location("prek_hooks_entry", hook_path)
    assert spec is not None
    assert spec.loader is not None
    hook = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(hook)
    monkeypatch.setenv("NUCLEUS_TEST_SECRET", "must-not-appear")
    root = _APPLY_PATH.parents[1]
    real_run = stream.run

    def phase(marker: str, invoke) -> tuple[list[int], str, str]:
        """Run one real child behind the script's stream and verify it live."""
        ready = tmp_path / f"{marker}-ready"
        gate = tmp_path / f"{marker}-gate"
        script = (
            "import pathlib, sys, time\n"
            f"print({marker!r}, flush=True)\n"
            f"pathlib.Path({str(ready)!r}).touch()\n"
            f"while not pathlib.Path({str(gate)!r}).exists():\n"
            "    time.sleep(0.02)\n"
            f"print({(marker + '-error')!r}, file=sys.stderr, flush=True)\n"
            "raise SystemExit(4)\n"
        )
        observed: list[tuple[tuple[str, ...], dict[str, object]]] = []

        def fake_run(command, **options):
            """Record the script options and run a real child process."""
            observed.append((tuple(command), dict(options)))
            return real_run(
                (sys.executable, "-c", script),
                display=options["display"],
                label=options["label"],
                cwd=options.get("cwd"),
                env=options.get("env"),
                check=False,
            )

        monkeypatch.setattr(stream, "run", fake_run)
        results: list[int] = []
        errors: list[BaseException] = []

        def run() -> None:
            """Run the production call and record its status or error."""
            try:
                results.append(invoke())
            except BaseException as error:  # noqa: BLE001 -- asserted below
                errors.append(error)

        thread = threading.Thread(target=run)
        thread.start()
        output = ""
        error = ""
        deadline = time.monotonic() + 5
        try:
            while time.monotonic() < deadline:
                captured = capsys.readouterr()
                output += captured.out
                error += captured.err
                if ready.exists() and marker in output:
                    break
                time.sleep(0.02)
            assert thread.is_alive()
            assert ready.exists()
            assert marker in output
            gate.write_text("release", encoding="utf-8")
        finally:
            if thread.is_alive():
                gate.write_text("release", encoding="utf-8")
            thread.join(timeout=5)
        captured = capsys.readouterr()
        output += captured.out
        error += captured.err
        assert not thread.is_alive()
        assert errors == []
        assert f"{marker}-error" in error
        assert "must-not-appear" not in output
        assert "must-not-appear" not in error
        return results, output, error

    applied, apply_output, apply_error = phase(
        "apply-marker", lambda: launcher.main(("status",))
    )
    assert applied == [4]
    assert "apply: apply-marker" in apply_output
    assert "apply: apply-marker-error" in apply_error

    checked, check_output, check_error = phase(
        "check-marker",
        lambda: hook.run_check(["src/a.py"], root, scoped=True),
    )
    assert checked == [4]
    assert "check: check-marker" in check_output
    assert "check: check-marker-error" in check_error


def test_main_reports_one_interrupt_line_and_the_sigint_status(
    launcher: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """An interrupt during the child run becomes one line and status 130."""

    def interrupted(_command: Sequence[str], **_options: object) -> process.Completed:
        """Answer the way the supervising run answers the operator's interrupt."""
        raise KeyboardInterrupt

    monkeypatch.setattr(stream, "run", interrupted)

    assert launcher.main(("status",)) == 130

    captured = capsys.readouterr()
    assert captured.out == ""
    assert [line for line in captured.err.splitlines() if line.strip()] == [
        "apply: interrupted"
    ]
