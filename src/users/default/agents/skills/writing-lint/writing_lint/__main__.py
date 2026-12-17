"""Run writing-lint with python -m writing_lint."""

from .cli import main

"""Public API of this module."""
__all__ = ()

if __name__ == "__main__":
    raise SystemExit(main())
