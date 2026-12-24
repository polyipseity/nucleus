"""The live apply launcher runs the checkout's own command through locked uv.

``scripts/apply.py`` is the entry point on a live checkout. The test loads it by
path so the subprocess it would start is replaced and the real checkout is never
touched.
"""

import importlib.util
import subprocess
from collections.abc import Mapping, Sequence
from pathlib import Path
from types import ModuleType

import pytest

"""Public API of this test module (empty)."""
__all__ = ()

"""The launcher under test, whose path cannot be imported by module name."""
_APPLY_PATH = Path(__file__).resolve().parents[2] / "scripts" / "apply.py"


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

    def fake_run(
        cmd: Sequence[str],
        env: Mapping[str, str] | None = None,
        **kwargs: object,
    ) -> subprocess.CompletedProcess[str]:
        """Record one child run and answer with a non-zero exit code."""
        if env is None:
            raise TypeError("the launcher must hand the child an environment")
        runs.append((tuple(cmd), env, dict(kwargs)))
        return subprocess.CompletedProcess(cmd, 3)

    monkeypatch.setattr(subprocess, "run", fake_run)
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
    assert "VIRTUAL_ENV" not in environment
    assert environment["NUCLEUS_KEEP_ME"] == "kept"
    assert options == {"check": False, "shell": False}
