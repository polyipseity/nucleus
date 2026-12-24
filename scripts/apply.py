#!/usr/bin/env python

"""Launch the live checkout's own ``nucleus apply`` through locked uv."""

import os
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path

"""Public API of this module."""
__all__ = ("main",)

"""The checkout root, resolved from this launcher's location under ``scripts/``."""
_CHECKOUT_ROOT = Path(__file__).resolve().parent.parent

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


def main(argv: Sequence[str] | None = None) -> int:
    """Run the checkout's ``nucleus apply`` with ``argv`` and return its exit status."""
    arguments = tuple(sys.argv[1:] if argv is None else argv)
    environment = os.environ.copy()
    environment.pop("VIRTUAL_ENV", None)
    completed = subprocess.run(
        _command(arguments),
        env=environment,
        check=False,
        shell=False,
    )
    return completed.returncode


if __name__ == "__main__":
    raise SystemExit(main())
