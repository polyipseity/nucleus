#!/usr/bin/env python
# /// script
# dependencies = []
# requires-python = ">=3.10.0"
# ///
"""Cross-platform Python wrapper for prek hooks.

Runs the ``check`` command from ``src/nucleus_check`` through the shared checkout
child driver. The test hook runs ``nucleus test``, the repository test command,
which runs the full suite including the ``pytest`` step and accepts no file
arguments. The hook uses the same driver for ``nucleus_test`` on Windows, where
no Nix is available, and ``nix run ./src#nucleus -- test`` everywhere else,
where the store carries the tools.

In a linked worktree, git finds the hook in the canonical ``.git/hooks``, and
prek resolves the repository from that hook directory.
"""
# WHY: a push from a linked worktree gates the canonical checkout's suite, so run
# the test hook here first and push with `SKIP=repo-test`.

import argparse
import importlib
import importlib.util
import os
import sys
from collections.abc import Callable
from pathlib import Path
from types import ModuleType
from typing import TYPE_CHECKING, cast

if TYPE_CHECKING:
    from nucleus.core.stream import Display

"""Public API of this module (empty)."""
__all__ = ()

"""The core package directory beside the scripts directory."""
_CORE = Path(__file__).resolve().parent.parent / "src" / "nucleus" / "core"

"""The checkout src directory added to sys.path for the live import."""
_CHECKOUT_SRC = _CORE.parent.parent
if str(_CHECKOUT_SRC) not in sys.path:
    sys.path.insert(0, str(_CHECKOUT_SRC))

"""The checkout's observed-child runner module."""
stream = importlib.import_module("nucleus.core.stream")

"""The dynamically imported display enum pinned to its static type."""
# WHY: the module is imported dynamically, so its enum needs a static type.
_Display = cast("type[Display]", stream.Display)


def _load_module(name: str, filename: str) -> ModuleType:
    """Load one core module from ``_CORE`` without importing the nucleus package."""
    path = _CORE / filename
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot load the shared module from {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _load_nix_config() -> Callable[[str | None], str]:
    """Return the shared ``nix_config`` loaded from its module file."""
    # WHY by path: the hook runs under `uv run` with no dependencies, so importing
    # the `nucleus` package would pull the command tree's dependencies it cannot see.
    module = _load_module("nucleus_core_nixconf", "nixconf.py")
    # WHY the cast: a module loaded by path carries no static attribute types.
    return cast("Callable[[str | None], str]", vars(module)["nix_config"])


def _load_command_driver() -> Callable[[], str]:
    """Return the shared checkout driver loaded from its module file."""
    module = _load_module("nucleus_core_command", "command.py")
    # WHY the cast: a module loaded by path carries no static attribute types.
    return cast("Callable[[], str]", vars(module)["command_driver"])


"""The shared Nix configuration merger, loaded from the core file so no import is needed."""
nix_config = _load_nix_config()

"""The shared checkout driver program, loaded from the core file so no import is needed."""
command_driver = _load_command_driver()

"""The git repository bindings the test hook must not hand to the suite it starts."""
# WHY: the test hook runs as a pre-push hook, where git binds these variables to
# the outer repository; the suite creates repositories of its own and must not
# inherit them, or `git init` writes into the outer history instead.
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


def _suite_environment() -> dict[str, str]:
    """Return the caller's environment less the git repository bindings.

    Both halves of :func:`run_test` start the same suite, so both take their
    environment from here: the suite creates repositories of its own and must
    never see the outer checkout's git bindings, on any host.
    """
    env = os.environ.copy()
    for name in _GIT_REPOSITORY_VARIABLES:
        env.pop(name, None)
    return env


def get_repo_root() -> Path:
    """Return the repository root directory.

    The script lives at ``<repo_root>/scripts/prek_hooks.py``, so the repo
    root is two levels up from the script file.

    Returns:
        Absolute path to the repository root directory.
    """
    return Path(__file__).resolve().parent.parent


def run_check(files: list[str], repo_root: Path, scoped: bool = False) -> int:
    """Run the check hook.

    The hook calls ``nucleus_check`` from the checkout's ``src`` through the
    shared checkout driver. The runtime tools the steps start
    (treefmt, pwsh, packer, nix) come from PATH via the bootstrap per-tool
    packages, core/default.nix sharedPackages, and the dev shell.

    Args:
        files: List of file paths (relative or absolute) to check.  May be
            empty, in which case all available checks are run.
        repo_root: Absolute path to the repository root, used to locate
            the check package.
        scoped: If True, pass ``--scoped`` to run in scoped mode
            (skip whole-repo checks).

    Returns:
        Exit code from the underlying check process(es).  0 on success,
        non-zero on failure.
    """
    # Intentionally NOT passing --no-fail-fast: check accumulates by default
    # (no-fail-fast). Runs on every commit — should report all issues.
    arguments: list[str] = []
    if scoped:
        arguments.append("--scoped")
    arguments.extend(files)
    cmd = [
        sys.executable,
        "-c",
        command_driver(),
        str(repo_root / "src"),
        "check",
        *arguments,
    ]
    result = stream.run(
        cmd,
        display=_Display("live"),
        label="check",
        cwd=repo_root,
        check=False,
    )
    if result.returncode != 0:
        print(
            f"scripts/prek_hooks.py: error: check failed (exit {result.returncode})",
            file=sys.stderr,
        )
        return result.returncode
    return 0


def run_test(files: list[str], repo_root: Path) -> int:
    """Run the repository test.

    Runs ``nucleus test``, the repository test command, which runs the full suite
    including the ``pytest`` step. On POSIX, delegates to
    ``nix run ./src#nucleus -- test``. On Windows, runs ``nucleus_test`` through
    the shared checkout driver, so the hook needs nothing beyond the interpreter
    it already runs under: a clean checkout can push before any dependency is
    installed.

    ``nucleus test`` accepts no file arguments; the ``files`` parameter is
    accepted for API consistency but ignored. Both halves hand the suite an
    environment without the git repository bindings, because the suite creates
    repositories of its own.

    Args:
        files: Ignored (``nucleus test`` does not scope by file).
        repo_root: Absolute path to the repository root.

    Returns:
        Exit code from the underlying test process.  0 on success, non-zero
        on failure.
    """
    if sys.platform != "win32":
        env = _suite_environment()
        env["NIX_CONFIG"] = nix_config(env.get("NIX_CONFIG"))
        # Intentionally NOT passing --no-fail-fast: test defaults to fail-fast.
        # CI explicitly passes --no-fail-fast to accumulate all failures.
        cmd = ["nix", "run", "./src#nucleus", "--", "test"]
        result = stream.run(
            cmd,
            display=_Display("live"),
            label="test",
            env=env,
            cwd=repo_root,
            check=False,
        )
        if result.returncode != 0:
            print(
                f"scripts/prek_hooks.py: error: test failed (exit {result.returncode})",
                file=sys.stderr,
            )
            return result.returncode
        return 0

    cmd = [
        sys.executable,
        "-c",
        command_driver(),
        str(repo_root / "src"),
        "test",
    ]
    result = stream.run(
        cmd,
        display=_Display("live"),
        label="test",
        env=_suite_environment(),
        cwd=repo_root,
        check=False,
    )
    if result.returncode != 0:
        print(
            f"scripts/prek_hooks.py: error: test failed (exit {result.returncode})",
            file=sys.stderr,
        )
        return result.returncode
    return 0


def main() -> int:
    """Entry point for the prek hook wrapper.

    Parses command-line arguments, resolves the repository root, and
    dispatches to the appropriate hook implementation (``check`` or
    ``test``).

    Returns:
        Exit code from the dispatched hook.  0 on success, non-zero on
        failure.  Returns 1 for an unrecognized hook name.
    """
    parser = argparse.ArgumentParser(
        description="Cross-platform prek hook wrapper",
    )
    parser.add_argument(
        "--scoped",
        action="store_true",
        help="Run in scoped mode (skip whole-repo checks)",
    )
    parser.add_argument(
        "hook",
        choices=["check", "test"],
        help="Hook to run",
    )
    parser.add_argument(
        "files",
        nargs="*",
        help="Files to process",
    )
    args = parser.parse_args()

    repo_root = get_repo_root()

    if args.hook == "check":
        return run_check(args.files, repo_root, scoped=args.scoped)
    elif args.hook == "test":
        return run_test(args.files, repo_root)
    else:
        print(
            f"scripts/prek_hooks.py: error: unknown hook '{args.hook}'", file=sys.stderr
        )
        return 1


def __main__() -> None:
    """Run the main entry point and translate the return code to an exit.

    Wraps ``main()`` so that its integer return value becomes the process
    exit code.  Catches ``KeyboardInterrupt`` and exits with code 2.
    """
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(2)


if __name__ == "__main__":
    __main__()
