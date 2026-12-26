"""``shell``: what POSIX scripts delegate to Python instead of reimplementing.

Each verb is one job a POSIX script should not carry a second implementation of:
the checkout resolution, the USER root, the label derivation, the usage block, the
presence probe, the eval-cache repair, or the Apple SDK line filter on
``nix print-dev-env`` output. A subprocess is the only boundary that keeps one
implementation of each.

WHY the label comes from the caller: a subprocess cannot see the script that ran
it, so the script exports ``NUCLEUS_OUTPUT_LABEL`` and every line this command
writes on its behalf carries that name. Run by hand, the same line carries this
command's own name, which is then the truth.
"""

import os
import re
import shutil
import sys
from pathlib import Path

from nucleus.core import nix, output, process, repo, roots, stream
from nucleus.core.platform_ import current_host
from nucleus_utils import shell_startup, usage
from nucleus_utils.console import error

"""Public API of this module."""
__all__ = ("filter_nix_dev_env", "run")

"""A line ``nix print-dev-env`` emits for one of the Apple SDK variables.

ref: allow-and-deny-lists.instructions.md#C3 -- Nix env debug output suppression
"""
_APPLE_SDK_VARIABLE_LINE = re.compile(
    r"^(DEVELOPER_DIR=|SDKROOT=|NIX_APPLE_SDK_VERSION=)"
    r"|^export (DEVELOPER_DIR|SDKROOT|NIX_APPLE_SDK_VERSION)$"
    r"|^unset (DEVELOPER_DIR|SDKROOT|NIX_APPLE_SDK_VERSION)$"
)

"""The variable a calling script exports to name itself on every line."""
_LABEL_VARIABLE = "NUCLEUS_OUTPUT_LABEL"

"""The label this command writes under when no script named itself."""
_OWN_LABEL = "utils"


def filter_nix_dev_env(text: str) -> str:
    """Return ``nix print-dev-env`` output with the Apple SDK lines removed.

    A line that assigns, exports, or unsets ``DEVELOPER_DIR``, ``SDKROOT``, or
    ``NIX_APPLE_SDK_VERSION`` is dropped. Every other character passes through
    unchanged, including Unicode text and the input's line endings.
    """
    # WHY split on "\n" only: grep and nix print-dev-env break lines there, so
    # Unicode line separators and CR characters stay part of their line.
    lines = text.split("\n")
    last = len(lines) - 1
    return "".join(
        f"{line}\n" if index < last else line
        for index, line in enumerate(lines)
        if _APPLE_SDK_VARIABLE_LINE.match(line) is None
    )


def run(args: tuple[str, ...]) -> int:
    """Dispatch one ``nucleus utils shell`` call and return its exit code."""
    if not args or args[0] in ("-h", "--help"):
        sys.stdout.write(usage.SHELL)
        return 0
    verb, rest = args[0], args[1:]
    match verb:
        case "command-label":
            return _command_label(rest)
        case "filter-nix-dev-env":
            return _filter_nix_dev_env(rest)
        case "print-usage":
            return _print_usage(rest)
        case "repo-root":
            return _repo_root(rest)
        case "require-command":
            return _require_command(rest)
        case "run-nix":
            return _run_nix(rest)
        case "user-root":
            return _user_root(rest)
        case "zsh-agent-session":
            return shell_startup.run_zsh_agent_session(rest)
        case "zsh-hook":
            return shell_startup.run_zsh_hook(rest)
        case "zsh-mkdir":
            return shell_startup.run_zsh_mkdir(rest)
        case "zsh-run-command":
            return shell_startup.run_zsh_run_command(rest)
        case "zsh-scrub-env":
            return shell_startup.run_zsh_scrub_env(rest)
    error(f"unknown verb: {verb}")
    sys.stderr.write(usage.SHELL)
    return 1


def _command_label(args: tuple[str, ...]) -> int:
    """Print the F1 label a script path implies."""
    if len(args) != 1:
        return _refuse()
    sys.stdout.write(f"{output.command_label(args[0])}\n")
    return 0


def _filter_nix_dev_env(args: tuple[str, ...]) -> int:
    """Filter ``nix print-dev-env`` output on stdin and write it to stdout."""
    if args:
        return _refuse()
    # WHY bytes and surrogateescape: the pipeline is byte-oriented and runs in
    # locales that may not decode every byte; text streams would also translate
    # newlines on Windows and in universal-newline mode.
    raw = sys.stdin.buffer.read()
    text = raw.decode("utf-8", errors="surrogateescape")
    filtered = filter_nix_dev_env(text)
    sys.stdout.buffer.write(filtered.encode("utf-8", errors="surrogateescape"))
    return 0


def _print_usage(args: tuple[str, ...]) -> int:
    """Print the usage block :func:`nucleus.core.output.format_usage` renders."""
    if not 1 <= len(args) <= 3:
        return _refuse()
    name = args[0]
    options = args[1] if len(args) > 1 else ""
    detail = args[2] if len(args) > 2 else None
    sys.stdout.write(output.format_usage(name, options, detail))
    return 0


def _repo_root(args: tuple[str, ...]) -> int:
    """Print the live checkout the script running from ``args[0]`` belongs to."""
    if len(args) > 1:
        return _refuse()
    script_dir = Path(args[0]) if args else None
    try:
        root = repo.script_repository_root(script_dir, warn=_printer().warn)
    except repo.RepositoryError as failure:
        return _printer().error(str(failure))
    sys.stdout.write(f"{root}\n")
    return 0


def _require_command(args: tuple[str, ...]) -> int:
    """Fail with status 1, naming the first command ``PATH`` cannot resolve."""
    if not args:
        return _refuse()
    for name in args:
        if shutil.which(name) is None:
            _printer().die(f"{name} is required but was not found in PATH")
    return 0


def _run_nix(args: tuple[str, ...]) -> int:
    """Run one command, repairing the eval cache once for the named defect."""
    if not args:
        return _refuse()
    command = args

    def attempt(repair: bool) -> process.Completed:
        """Run ``command`` once, extending ``NIX_CONFIG`` for the retry."""
        environment = dict(os.environ)
        if repair:
            environment["NIX_CONFIG"] = nix.repair_config(
                environment.get("NIX_CONFIG", "")
            )
        return stream.run(
            command,
            display=stream.Display.LIVE,
            label="run-nix",
            env=environment,
        )

    return nix.run_repairing_eval_cache(attempt, warn=_printer().warn)


def _user_root(args: tuple[str, ...]) -> int:
    """Print the USER data root, honouring ``NUCLEUS_USER_ROOT``."""
    if args:
        return _refuse()
    sys.stdout.write(f"{roots.user_root(current_host())}\n")
    return 0


def _printer() -> output.Printer:
    """Return this process's printers under the name of the script that ran it."""
    label = os.environ.get(_LABEL_VARIABLE)
    return output.Printer(
        command=label if bool(label) else _OWN_LABEL,
        palette=output.palette(),
        stdout=sys.stdout,
        stderr=sys.stderr,
    )


def _refuse() -> int:
    """Print the verb usage and return the status a refused call exits with."""
    sys.stderr.write(usage.SHELL)
    return 1
