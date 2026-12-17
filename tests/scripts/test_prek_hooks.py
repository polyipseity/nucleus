"""The pre-push hook runs the ported command and keeps the caller's Nix settings.

``scripts/prek-hooks.py`` is the entry point ``prek.toml`` fires for the
repository's own check and test hooks, so both halves run on every push of a
green tree. The Windows half used to hand the suite to ``scripts/test.ps1``,
which no longer exists, and the POSIX half replaced ``NIX_CONFIG`` outright,
dropping whatever the caller set. A host whose store sits below its own
``min-free`` threshold lost the ``min-free = 0`` that lets work through, and the
hook's ``nix run`` then waited on a collector loop that cannot terminate.
"""

import importlib.util
import subprocess
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from types import ModuleType

import pytest

"""Public API of this test module (empty)."""
__all__ = ()

"""The hook script under test, whose path cannot be imported by module name."""
_HOOK_PATH = Path(__file__).resolve().parents[2] / "scripts" / "prek-hooks.py"

"""The features the hook's own ``nix run`` needs, as it has to write them."""
_REQUIRED_CONFIG = "experimental-features = nix-command flakes"

"""The threshold the hook applies when the caller names none."""
_FREE_THRESHOLD = "min-free = 0"

"""What the hook writes when the caller sets nothing at all."""
_DEFAULT_CONFIG = f"{_REQUIRED_CONFIG}\n{_FREE_THRESHOLD}"


@pytest.fixture(scope="module")
def hook() -> ModuleType:
    """Return the hook script loaded from its path, without running its entry."""
    spec = importlib.util.spec_from_file_location("prek_hooks", _HOOK_PATH)
    if spec is None or spec.loader is None:
        raise ImportError(f"the hook script cannot be loaded: {_HOOK_PATH}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def captured(
    monkeypatch: pytest.MonkeyPatch,
) -> list[tuple[Sequence[str], Mapping[str, str] | None]]:
    """Record every command the hook runs and the environment it hands over.

    The run itself is faked, so no test here needs Nix or Windows: the property
    under test is the command and the environment the hook builds, which is the
    half that broke.
    """
    runs: list[tuple[Sequence[str], Mapping[str, str] | None]] = []

    def fake_run(
        cmd: Sequence[str],
        env: Mapping[str, str] | None = None,
        **kwargs: object,
    ) -> subprocess.CompletedProcess[str]:
        """Record one run and answer success."""
        del kwargs
        runs.append((list(cmd), env))
        return subprocess.CompletedProcess(cmd, 0)

    monkeypatch.setattr(subprocess, "run", fake_run)
    return runs


@pytest.mark.parametrize(
    ("inherited", "expected"),
    [
        (None, _DEFAULT_CONFIG),
        ("", _DEFAULT_CONFIG),
        (
            "min-free = 0\nmax-free = 0",
            f"min-free = 0\nmax-free = 0\n{_REQUIRED_CONFIG}",
        ),
        (
            "experimental-features = nix-command",
            f"experimental-features = nix-command flakes\n{_FREE_THRESHOLD}",
        ),
        (
            "min-free = 0\nexperimental-features = flakes\nmax-free = 0",
            "min-free = 0\nexperimental-features = flakes nix-command\nmax-free = 0",
        ),
        (
            "access-tokens = github.com=token\nexperimental-features = nix-command flakes",
            (
                "access-tokens = github.com=token\n"
                f"experimental-features = nix-command flakes\n{_FREE_THRESHOLD}"
            ),
        ),
    ],
)
def test_nix_config_keeps_every_inherited_setting(
    hook: ModuleType, inherited: str | None, expected: str
) -> None:
    """The features are added to the caller's configuration, never swapped for it."""
    assert hook.nix_config(inherited) == expected


def test_posix_test_hook_hands_nix_the_merged_config(
    hook: ModuleType,
    captured: list[tuple[Sequence[str], Mapping[str, str] | None]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The POSIX half keeps the caller's settings and adds the features to them."""
    # WHY the pinned platform: `run_test` branches on the host, so without this
    # the case would assert the POSIX command on a Windows runner and fail there.
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setenv("NIX_CONFIG", "min-free = 0\nmax-free = 0")
    assert hook.run_test([], _HOOK_PATH.parent.parent) == 0
    cmd, env = captured[-1]
    assert list(cmd) == ["nix", "run", "./src#test"]
    assert env is not None
    assert env["NIX_CONFIG"] == f"min-free = 0\nmax-free = 0\n{_REQUIRED_CONFIG}"


def test_windows_test_hook_dispatches_the_ported_command(
    hook: ModuleType,
    captured: list[tuple[Sequence[str], Mapping[str, str] | None]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The Windows half runs ``nucleus_test`` in this interpreter, with no pwsh."""
    monkeypatch.setattr(sys, "platform", "win32")
    root = _HOOK_PATH.parent.parent
    assert hook.run_test([], root) == 0
    cmd, _ = captured[-1]
    assert cmd[0] == sys.executable
    assert cmd[1] == "-c"
    assert "from nucleus_test import main" in cmd[2]
    assert cmd[3] == str(root / "src")
    assert not any("test.ps1" in part or part == "pwsh" for part in cmd)
