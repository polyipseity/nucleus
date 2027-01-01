"""The pre-push hook runs the check and test commands and keeps the caller's Nix settings.

``scripts/prek_hooks.py`` is the entry point ``prek.toml`` fires for the
repository's own check and test hooks. It runs ``nucleus check`` through the
shared checkout driver and runs the test suite through
``nix run ./src#nucleus -- test`` on POSIX or the same checkout driver for
``nucleus_test`` on Windows. Its Nix configuration merges the caller's
``NIX_CONFIG`` with the features the hook's ``nix run`` needs and
``min-free = 0``, so a store below its own threshold never leaves the hook's
``nix run`` waiting on a collector loop.
"""

import importlib.util
import sys
import tomllib
from collections.abc import Mapping, Sequence
from pathlib import Path
from types import ModuleType

import pytest

from nucleus.core import process, stream
from nucleus.core.command import command_argv, command_driver
from nucleus_check.checks import registered as registered_check_steps
from nucleus_test.checks import registered as registered_test_steps

"""Public API of this test module (empty)."""
__all__ = ()

"""The hook script under test, whose path cannot be imported by module name."""
_HOOK_PATH = Path(__file__).resolve().parents[2] / "scripts" / "prek_hooks.py"

"""The prek configuration declaring the repository hook ids."""
_PREK_CONFIG = Path(__file__).resolve().parents[2] / "prek.toml"

"""The features the hook's own ``nix run`` needs, as it has to write them."""
_REQUIRED_CONFIG = "experimental-features = dynamic-derivations flakes nix-command"

"""The threshold the hook applies when the caller names none."""
_FREE_THRESHOLD = "min-free = 0"

"""What the hook writes when the caller sets nothing at all."""
_DEFAULT_CONFIG = f"{_REQUIRED_CONFIG}\n{_FREE_THRESHOLD}"

"""The git repository bindings a pre-push hook carries for the outer checkout."""
_GIT_REPOSITORY_VARIABLES = (
    "GIT_ALTERNATE_OBJECT_DIRECTORIES",
    "GIT_COMMON_DIR",
    "GIT_DIR",
    "GIT_INDEX_FILE",
    "GIT_NAMESPACE",
    "GIT_OBJECT_DIRECTORY",
    "GIT_PREFIX",
    "GIT_WORK_TREE",
)


def _hook_ids() -> tuple[str, ...]:
    """Return every hook id declared in ``prek.toml``, in file order."""
    document: Mapping[str, object] = tomllib.loads(
        _PREK_CONFIG.read_text(encoding="utf-8")
    )
    repos = document.get("repos")
    if not isinstance(repos, list):
        raise TypeError("prek.toml has no repos array")
    ids: list[str] = []
    for repo in repos:
        if not isinstance(repo, Mapping):
            raise TypeError("prek.toml has a repo entry that is not a table")
        hooks = repo.get("hooks")
        if hooks is None:
            continue
        if not isinstance(hooks, list):
            raise TypeError("prek.toml has a repo hooks value that is not an array")
        for hook in hooks:
            if not isinstance(hook, Mapping):
                raise TypeError("prek.toml has a hook entry that is not a table")
            hook_id = hook.get("id")
            if not isinstance(hook_id, str):
                raise TypeError("prek.toml has a hook entry without a string id")
            ids.append(hook_id)
    return tuple(ids)


def test_the_python_check_hooks_are_absent_from_prek() -> None:
    """The check and test commands own ruff, ty, and pytest, not prek hooks."""
    ids = _hook_ids()

    assert "ruff-check" not in ids
    assert "ty-check" not in ids
    assert "test-pytest" not in ids
    assert {"ruff-format", "repo-check", "repo-test"} <= set(ids)


def test_the_check_registry_owns_the_ruff_and_ty_steps() -> None:
    """Steps 04 and 06 register the ruff and ty checks."""
    names = {step.number: step.name for step in registered_check_steps()}

    assert names[4] == "Python lint with ruff"
    assert names[6] == "Python type check with ty"


def test_the_test_registry_owns_the_pytest_step() -> None:
    """Step 03 registers the pytest id."""
    steps = {step.id: step for step in registered_test_steps()}

    assert "pytest" in steps
    assert steps["pytest"].number == 3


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
    under test is the command and the environment the hook builds.
    """
    runs: list[tuple[Sequence[str], Mapping[str, str] | None]] = []

    def fake_run(cmd: Sequence[str], **options: object) -> process.Completed:
        """Record one run and answer success."""
        env = options.get("env")
        if env is not None and not isinstance(env, Mapping):
            raise TypeError(f"unexpected env: {env!r}")
        runs.append((list(cmd), env))
        return process.Completed(argv=tuple(cmd), returncode=0, stdout="", stderr="")

    monkeypatch.setattr(stream, "run", fake_run)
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
            (
                "experimental-features = nix-command dynamic-derivations flakes\n"
                f"{_FREE_THRESHOLD}"
            ),
        ),
        (
            "min-free = 0\nexperimental-features = flakes\nmax-free = 0",
            (
                "min-free = 0\nexperimental-features = flakes dynamic-derivations "
                "nix-command\nmax-free = 0"
            ),
        ),
        (
            "access-tokens = github.com=token\nexperimental-features = nix-command flakes",
            (
                "access-tokens = github.com=token\n"
                "experimental-features = nix-command flakes dynamic-derivations\n"
                f"{_FREE_THRESHOLD}"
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
    assert list(cmd) == ["nix", "run", "./src#nucleus", "--", "test"]
    assert env is not None
    assert env["NIX_CONFIG"] == f"min-free = 0\nmax-free = 0\n{_REQUIRED_CONFIG}"


def test_posix_test_hook_drops_git_repository_variables(
    hook: ModuleType,
    captured: list[tuple[Sequence[str], Mapping[str, str] | None]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The suite the hook starts creates its own repositories, so it must not inherit git's."""
    # WHY the pinned platform: `run_test` branches on the host, and only the POSIX
    # half hands the environment to `nix run`.
    monkeypatch.setattr(sys, "platform", "linux")
    for name in _GIT_REPOSITORY_VARIABLES:
        monkeypatch.setenv(name, f"/outer/{name}")
    monkeypatch.setenv("NUCLEUS_HOOK_PROBE", "kept")
    assert hook.run_test([], _HOOK_PATH.parent.parent) == 0
    _, env = captured[-1]
    assert env is not None
    assert [name for name in _GIT_REPOSITORY_VARIABLES if name in env] == []
    assert env["NUCLEUS_HOOK_PROBE"] == "kept"


def test_windows_test_hook_dispatches_through_python(
    hook: ModuleType,
    captured: list[tuple[Sequence[str], Mapping[str, str] | None]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The Windows half runs ``nucleus_test`` and filters the environment the same way.

    ``prek.toml`` gates the test hook on pre-push with no OS restriction, so the
    Windows half runs the same suite, which creates repositories of its own and
    must not inherit the outer checkout's git bindings either.
    """
    monkeypatch.setattr(sys, "platform", "win32")
    for name in _GIT_REPOSITORY_VARIABLES:
        monkeypatch.setenv(name, f"/outer/{name}")
    monkeypatch.setenv("NUCLEUS_HOOK_PROBE", "kept")
    root = _HOOK_PATH.parent.parent
    assert hook.run_test([], root) == 0
    cmd, env = captured[-1]
    assert tuple(cmd) == command_argv(root / "src", "test")
    assert cmd[2] == command_driver()
    assert not any("test.ps1" in part or part == "pwsh" for part in cmd)
    assert env is not None
    assert [name for name in _GIT_REPOSITORY_VARIABLES if name in env] == []
    assert env["NUCLEUS_HOOK_PROBE"] == "kept"


def test_the_check_hook_runs_the_shared_checkout_driver(
    hook: ModuleType,
    captured: list[tuple[Sequence[str], Mapping[str, str] | None]],
) -> None:
    """The check hook builds the same child argv as the shared checkout driver."""
    root = _HOOK_PATH.parent.parent
    assert hook.run_check(["src/a.py"], root, scoped=True) == 0
    cmd, _ = captured[-1]
    assert tuple(cmd) == command_argv(root / "src", "check", "--scoped", "src/a.py")
    assert cmd[2] == command_driver()


def test_repo_hook_keeps_nucleus_owned_command_labels() -> None:
    """The prek repository hook keeps its own check/test labels and error prefix."""
    source = (
        Path(__file__)
        .resolve()
        .parents[2]
        .joinpath("scripts", "prek_hooks.py")
        .read_text(encoding="utf-8")
    )
    assert 'label="check"' in source
    assert 'label="test"' in source
    assert '"nucleus: shell:' not in source
    assert "scripts/prek_hooks.py: error:" in source
