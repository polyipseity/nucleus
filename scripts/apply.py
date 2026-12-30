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

# WHY importlib: the checkout launcher resolves the live modules from the
# inserted src path, so checkout edits apply before the store package rebuilds.
"""The checkout's observed-child runner module."""
stream = importlib.import_module("nucleus.core.stream")

"""The shared CLI parser and renderer."""
cli = importlib.import_module("nucleus.core.cli")

"""The shared strict-mode environment policy."""
sudo = importlib.import_module("nucleus.core.sudo")

"""The launcher-only flag consumed before apply arguments."""
_NONINTERACTIVE = "--non-interactive"

"""The status a SIGINT reports, which is the shell's 128 plus the signal number."""
_SIGINT_STATUS = 130

"""The help line documenting the launcher-only flag."""
_NONINTERACTIVE_HELP = (
    "  --non-interactive  Forbid privilege prompts "
    "(equivalent to NUCLEUS_NONINTERACTIVE=1).\n"
)

"""The static store driver that dispatches through the checkout's own package."""
_DRIVER = (
    "import sys; sys.path.insert(0, sys.argv[1]); "
    "from nucleus import Invocation; from nucleus.store import main; "
    'raise SystemExit(main(Invocation("nucleus", tuple(sys.argv[2:]), frozenset(), {})))'
)


def _spec():
    """Return the host apply command's declarative grammar."""
    if sys.platform == "win32":
        module = importlib.import_module("nucleus_windows.apply")
    else:
        module = importlib.import_module("nucleus_apply.cli")
    return module.COMMAND_SPEC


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


def _help_text(arguments: Sequence[str]) -> str | None:
    """Return the shared help text when ``arguments`` request help, else ``None``."""
    spec = _spec()
    try:
        parsed = cli.parse(spec, arguments)
    except cli.UsageError:
        return None
    if parsed.help:
        return cli.render_help(spec, command=parsed.command)
    if parsed.command == ("status",) and sys.platform == "win32":
        status_spec = importlib.import_module("nucleus_apply.cli").COMMAND_SPEC
        try:
            status_parsed = cli.parse(status_spec, ("status", *parsed.args))
        except cli.UsageError:
            return None
        if status_parsed.help:
            return cli.render_help(status_spec, command=("status",))
    return None


def main(argv: Sequence[str] | None = None) -> int:
    """Run the checkout's ``nucleus apply`` with ``argv`` and return its exit status."""
    raw = tuple(sys.argv[1:] if argv is None else argv)
    strict = bool(raw) and raw[0] == _NONINTERACTIVE
    arguments = raw[1:] if strict else raw
    if _NONINTERACTIVE in arguments:
        try:
            cli.parse(_spec(), arguments)
        except cli.UsageError as error:
            return cli.fail_usage(_spec(), error)
        return cli.fail_usage(
            _spec(),
            cli.UsageError(
                f"unknown option '{_NONINTERACTIVE}'",
                cli.render_usage(_spec(), command=()),
            ),
        )
    help_text = _help_text(arguments)
    if help_text is not None:
        sys.stdout.write(help_text + _NONINTERACTIVE_HELP if strict else help_text)
        sys.stdout.flush()
        return 0
    environment = os.environ.copy()
    if strict:
        environment = sudo.with_noninteractive_env(environment)
    try:
        completed = stream.run(
            _command(arguments),
            display=stream.Display.LIVE,
            label="apply",
            env=environment,
            unset_env=("VIRTUAL_ENV",),
            # WHY inherited console: the nested apply passes the operator's
            # terminal through so interactive sudo prompts keep their tty.
            stdio=stream.Stdio.INHERIT,
            check=False,
        )
    except KeyboardInterrupt:
        # WHY one line instead of the raised exception: an uncaught
        # KeyboardInterrupt leaves Python to print a traceback and report status
        # 1, while the operator's own interrupt is the whole story and the shell
        # convention for it is 128 plus the signal number. The nested apply
        # reports its own interrupt when the signal reaches it, and the runner
        # ends its tree either way. WHY no terminal repair here: the guard covers
        # the post-activation job phase, which is where a step can leave the
        # terminal in raw mode, while every other phase reads and writes the
        # terminal without changing its modes, so an interrupt there leaves
        # nothing to restore.
        sys.stderr.write("apply: interrupted\n")
        sys.stderr.flush()
        return _SIGINT_STATUS
    return completed.returncode


if __name__ == "__main__":
    raise SystemExit(main())
