#!/usr/bin/env python

"""Launch the live checkout's own ``nucleus apply`` through locked uv."""

import importlib
import os
import sys
from collections.abc import Sequence
from pathlib import Path

"""Public API of this module."""
__all__ = ("main",)

"""The checkout root, resolved from this launcher's location under ``scripts/``."""
_CHECKOUT_ROOT = Path(__file__).resolve().parent.parent

"""The checkout src directory added to sys.path for the live import."""
_CHECKOUT_SRC = _CHECKOUT_ROOT / "src"
if str(_CHECKOUT_SRC) not in sys.path:
    sys.path.insert(0, str(_CHECKOUT_SRC))

"""The checkout's observed-child runner module."""
stream = importlib.import_module("nucleus.core.stream")

"""The shared disk-space policy the rendered usage reads."""
space = importlib.import_module("nucleus.core.space")

"""The static store driver that dispatches through the checkout's own package."""
_DRIVER = (
    "import sys; sys.path.insert(0, sys.argv[1]); "
    "from nucleus import Invocation; from nucleus.store import main; "
    'raise SystemExit(main(Invocation("nucleus", tuple(sys.argv[2:]), frozenset(), {})))'
)


def _command(argv: Sequence[str]) -> tuple[str, ...]:
    """Return the uv command that runs the checkout's ``nucleus apply`` with ``argv``."""
    return (
        "uv",
        "run",
        "--locked",
        "--project",
        str(_CHECKOUT_ROOT),
        "python",
        "-c",
        _DRIVER,
        str(_CHECKOUT_ROOT / "src"),
        "apply",
        *argv,
    )


def _usage_path() -> Path:
    """Return the shared apply usage resource for this host."""
    if sys.platform == "win32":
        return _CHECKOUT_ROOT / "src" / "nucleus_windows" / "apply-usage.txt"
    return _CHECKOUT_ROOT / "src" / "nucleus_apply" / "usage.txt"


def _usage() -> str:
    """Return the shared apply usage with the policy minimum rendered."""
    text = _usage_path().read_text(encoding="utf-8")
    return text.replace("{min_free_bytes}", str(space.minimum(space.load())))


def _apply_help_requested(arguments: Sequence[str]) -> bool:
    """Return whether ``arguments`` request the shared apply usage.

    The grammar stays aligned with ``_apply_help_requested`` in
    ``src/nucleus_bootstrap/cli.py`` and the help scanners in
    ``scripts/bootstrap.sh`` and ``scripts/bootstrap.ps1``.
    """
    if arguments in (("--help",), ("-h",)):
        return True
    if sys.platform == "win32":
        return False
    return (
        len(arguments) == 2
        and arguments[0] in ("status", "health-check")
        and arguments[1] in ("--help", "-h")
    )


def main(argv: Sequence[str] | None = None) -> int:
    """Run the checkout's ``nucleus apply`` with ``argv`` and return its exit status."""
    arguments = tuple(sys.argv[1:] if argv is None else argv)
    if _apply_help_requested(arguments):
        sys.stdout.write(_usage())
        return 0
    environment = os.environ.copy()
    environment.pop("VIRTUAL_ENV", None)
    completed = stream.run(
        _command(arguments),
        display=stream.Display.LIVE,
        label="apply",
        env=environment,
        # WHY inherited console: the nested apply passes the operator's terminal
        # through so interactive sudo prompts keep their tty.
        stdio=stream.Stdio.INHERIT,
        check=False,
    )
    return completed.returncode


if __name__ == "__main__":
    raise SystemExit(main())
