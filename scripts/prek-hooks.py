#!/usr/bin/env python
# /// script
# dependencies = []
# requires-python = ">=3.10.0"
# ///
"""Cross-platform Python wrapper for prek hooks.

Runs the ``check`` command from ``src/nucleus_check`` through the same dispatch
body the app shim uses, and the test suite through the same body for
``nucleus_test`` on Windows, where no Nix is available, and through
``nix run ./src#test`` everywhere else, where the store carries the tools.
"""

import argparse
import os
import subprocess
import sys
from pathlib import Path

"""Public API of this module (empty)."""
__all__ = ()

"""The dispatch body of ``Sync-NucleusAppShim.ps1`` with ``check`` substituted."""
_CHECK_DISPATCH = (
    "import sys; sys.path.insert(0, sys.argv[1]); "
    "from nucleus import Invocation; from nucleus_check import main; "
    "raise SystemExit(main(Invocation('check', tuple(sys.argv[2:]), frozenset(), {})))"
)

"""The same body with ``test`` substituted, for the Windows half of that hook."""
_TEST_DISPATCH = (
    "import sys; sys.path.insert(0, sys.argv[1]); "
    "from nucleus import Invocation; from nucleus_test import main; "
    "raise SystemExit(main(Invocation('test', tuple(sys.argv[2:]), frozenset(), {})))"
)

"""The Nix features the hook's own ``nix run`` needs before it can start."""
_REQUIRED_NIX_FEATURES = ("nix-command", "flakes")

"""The Nix setting that carries those features."""
_NIX_FEATURES_KEY = "experimental-features"

"""The threshold the hook's own Nix child must not inherit from the host.

WHY: ``nix run`` blocks on the daemon's ``min-free`` and starts a collection it
cannot finish when the store is below that threshold, so a green tree fails the
push. Every nucleus step already sets this through ``merge_nix_config``; the hook
runs outside those steps, so it sets the same value itself.
"""
_NIX_FREE_KEY = "min-free"

"""The value that threshold takes, matching what every nucleus step applies."""
_NIX_FREE_VALUE = "0"


def merged_nix_config(inherited: str | None) -> str:
    """Return ``inherited`` with the hook's Nix features added, nothing removed.

    Replacing the caller's ``NIX_CONFIG`` costs it every setting it carries. A
    store below its ``min-free`` threshold is the case that bites: the dropped
    ``min-free = 0`` sends the hook's own ``nix run`` into a garbage collector
    loop that cannot terminate, so a green tree fails the push. Other settings
    survive verbatim, in their order, and the features are appended to the
    existing value so a caller's extra feature stays enabled.

    Args:
        inherited: The caller's ``NIX_CONFIG``, or ``None`` when it sets none.

    Returns:
        A configuration that still carries every inherited setting.
    """
    required = " ".join(_REQUIRED_NIX_FEATURES)
    if inherited is None or not inherited.strip():
        return f"{_NIX_FEATURES_KEY} = {required}\n{_NIX_FREE_KEY} = {_NIX_FREE_VALUE}"
    lines = inherited.splitlines()
    for index, line in enumerate(lines):
        key, separator, value = line.partition("=")
        if not separator or key.strip() != _NIX_FEATURES_KEY:
            continue
        features = value.split()
        missing = [item for item in _REQUIRED_NIX_FEATURES if item not in features]
        if not missing:
            return _with_free_threshold("\n".join(lines))
        lines[index] = f"{_NIX_FEATURES_KEY} = {' '.join([*features, *missing])}"
        return _with_free_threshold("\n".join(lines))
    return _with_free_threshold(
        f"{inherited.rstrip()}\n{_NIX_FEATURES_KEY} = {required}"
    )


def _with_free_threshold(config: str) -> str:
    """Return ``config`` with the hook's own ``min-free`` unless it sets one.

    A caller that names its own ``min-free`` keeps it: the value is the caller's
    decision, and the hook only refuses to run under the host's default.
    """
    if _NIX_FREE_KEY in {
        line.partition("=")[0].strip() for line in config.splitlines()
    }:
        return config
    return f"{config.rstrip()}\n{_NIX_FREE_KEY} = {_NIX_FREE_VALUE}"


def get_repo_root() -> Path:
    """Return the repository root directory.

    The script lives at ``<repo_root>/scripts/prek-hooks.py``, so the repo
    root is two levels up from the script file.

    Returns:
        Absolute path to the repository root directory.
    """
    return Path(__file__).resolve().parent.parent


def run_check(files: list[str], repo_root: Path, scoped: bool = False) -> int:
    """Run the check hook.

    The command is Python on every host, so the hook calls the package from the
    checkout's ``src`` with the shim's dispatch body; a ported command has no
    PowerShell or shell twin left to run. The runtime tools the steps start
    (treefmt, pwsh, packer, nix) come from PATH via bootstrap-deps, core.nix
    sharedPackages, and the dev shell.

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
    cmd = [
        sys.executable,
        "-c",
        _CHECK_DISPATCH,
        str(repo_root / "src"),
    ]
    if scoped:
        cmd.append("--scoped")
    if files:
        cmd.extend(files)
    result = subprocess.run(cmd, cwd=repo_root, shell=False, check=False)
    if result.returncode != 0:
        print(
            f"scripts/prek-hooks.py: error: check failed (exit {result.returncode})",
            file=sys.stderr,
        )
        return result.returncode
    return 0


def run_test(files: list[str], repo_root: Path) -> int:
    """Run the test suite.

    On POSIX, delegates to ``nix run ./src#test``.  On Windows, runs the ported
    ``nucleus_test`` command through the same dispatch body the app shim and the
    Nix wrapper use, so the hook needs nothing beyond the interpreter it already
    runs under: a clean checkout can push before any dependency is installed.

    The test suite runs the full suite and does not accept file arguments —
    the ``files`` parameter is accepted for API consistency but ignored.

    Args:
        files: Ignored (test suite does not scope by file).
        repo_root: Absolute path to the repository root.

    Returns:
        Exit code from the underlying test process.  0 on success, non-zero
        on failure.
    """
    if sys.platform != "win32":
        env = os.environ.copy()
        env["NIX_CONFIG"] = merged_nix_config(env.get("NIX_CONFIG"))
        # Intentionally NOT passing --no-fail-fast: test defaults to fail-fast.
        # CI explicitly passes --no-fail-fast to accumulate all failures.
        cmd = ["nix", "run", "./src#test"]
        result = subprocess.run(cmd, env=env, cwd=repo_root, shell=False, check=False)
        if result.returncode != 0:
            print(
                f"scripts/prek-hooks.py: error: test failed (exit {result.returncode})",
                file=sys.stderr,
            )
            return result.returncode
        return 0

    cmd = [
        sys.executable,
        "-c",
        _TEST_DISPATCH,
        str(repo_root / "src"),
    ]
    result = subprocess.run(cmd, cwd=repo_root, shell=False, check=False)
    if result.returncode != 0:
        print(
            f"scripts/prek-hooks.py: error: test failed (exit {result.returncode})",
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
            f"scripts/prek-hooks.py: error: unknown hook '{args.hook}'", file=sys.stderr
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
