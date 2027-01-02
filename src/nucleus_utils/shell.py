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

from nucleus.core import cli as core_cli
from nucleus.core import nix, output, process, repo, roots, stream
from nucleus.core.cli import Parsed, UsageError, render_usage
from nucleus.core.platform_ import current_host
from nucleus_logs import activity, schemas
from nucleus_utils import shell_startup
from nucleus_utils.spec import COMMAND_SPEC, require_action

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

"""The levels ``shell log`` accepts, mapped to the typed level each names."""
_LOG_LEVELS: dict[str, activity.Level] = {
    "notice": "notice",
    "warning": "warning",
    "error": "error",
}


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


def run(parsed: Parsed) -> int:
    """Dispatch one ``nucleus utils shell`` invocation from its parsed form."""
    verb = require_action(
        parsed,
        (
            "command-label",
            "filter-nix-dev-env",
            "hook",
            "log",
            "print-usage",
            "repo-root",
            "require-command",
            "run-nix",
            "user-root",
            "zsh-agent-session",
            "zsh-mkdir-mark",
            "zsh-run-command",
            "zsh-scrub-env",
        ),
    )
    match verb:
        case "command-label":
            sys.stdout.write(
                f"{output.command_label(core_cli.value(parsed, 'script-path'))}\n"
            )
            return 0
        case "filter-nix-dev-env":
            return _filter_nix_dev_env()
        case "hook":
            return shell_startup.run_zsh_hook(
                core_cli.value(parsed, "event"), core_cli.value(parsed, "pwd")
            )
        case "log":
            return _log(
                core_cli.value(parsed, "integration"),
                core_cli.value(parsed, "level"),
                " ".join(core_cli.values(parsed, "message")),
            )
        case "print-usage":
            name = core_cli.value(parsed, "name")
            options = (
                core_cli.value(parsed, "options") if "options" in parsed.values else ""
            )
            detail = (
                core_cli.value(parsed, "detail") if "detail" in parsed.values else None
            )
            sys.stdout.write(output.format_usage(name, options, detail))
            return 0
        case "repo-root":
            script_dir = (
                Path(core_cli.value(parsed, "script-dir"))
                if "script-dir" in parsed.values
                else None
            )
            return _repo_root(script_dir)
        case "require-command":
            return _require_command(core_cli.values(parsed, "name"))
        case "run-nix":
            command = core_cli.value(parsed, "command")
            args = core_cli.values(parsed, "args") if "args" in parsed.values else ()
            return _run_nix((command, *args))
        case "user-root":
            sys.stdout.write(f"{roots.user_root(current_host())}\n")
            return 0
        case "zsh-agent-session":
            return shell_startup.run_zsh_agent_session(
                core_cli.value(parsed, "env-var-names"),
                core_cli.value(parsed, "devin-path"),
            )
        case "zsh-mkdir-mark":
            args = core_cli.values(parsed, "args") if "args" in parsed.values else ()
            return shell_startup.run_zsh_mkdir_mark(core_cli.value(parsed, "cwd"), args)
        case "zsh-run-command":
            args = core_cli.values(parsed, "args") if "args" in parsed.values else ()
            return shell_startup.run_zsh_run_command(
                core_cli.value(parsed, "name"),
                core_cli.value(parsed, "default-dev-tools"),
                args,
            )
        case "zsh-scrub-env":
            return shell_startup.run_zsh_scrub_env()
    raise RuntimeError(f"unexpected shell command {verb}")


def _filter_nix_dev_env() -> int:
    """Filter ``nix print-dev-env`` output on stdin and write it to stdout."""
    # WHY bytes and surrogateescape: the pipeline is byte-oriented and runs in
    # locales that may not decode every byte; text streams would also translate
    # newlines on Windows and in universal-newline mode.
    raw = sys.stdin.buffer.read()
    text = raw.decode("utf-8", errors="surrogateescape")
    filtered = filter_nix_dev_env(text)
    sys.stdout.buffer.write(filtered.encode("utf-8", errors="surrogateescape"))
    return 0


def _log(integration: str, level: str, message: str) -> int:
    """Append one plain activity line for ``integration`` without terminal output."""
    if integration not in schemas.PLAIN_LOG_INTEGRATIONS.values():
        raise _log_usage_error(
            "integration must be one of: "
            + ", ".join(sorted(schemas.PLAIN_LOG_INTEGRATIONS.values()))
        )
    typed_level = _LOG_LEVELS.get(level)
    if typed_level is None:
        raise _log_usage_error("level must be one of: " + ", ".join(_LOG_LEVELS))
    activity.append_plain(integration, typed_level, message)
    return 0


def _log_usage_error(message: str) -> UsageError:
    """Build one usage error for the ``shell log`` verb."""
    return UsageError(message, render_usage(COMMAND_SPEC, command=("shell", "log")))


def _repo_root(script_dir: Path | None) -> int:
    """Print the live checkout the script running from ``script_dir`` belongs to."""
    try:
        root = repo.script_repository_root(script_dir, warn=_printer().warn)
    except repo.RepositoryError as failure:
        return _printer().error(str(failure))
    sys.stdout.write(f"{root}\n")
    return 0


def _require_command(names: tuple[str, ...]) -> int:
    """Fail with status 1, naming the first command ``PATH`` cannot resolve."""
    for name in names:
        if shutil.which(name) is None:
            _printer().die(f"{name} is required but was not found in PATH")
    return 0


def _run_nix(command: tuple[str, ...]) -> int:
    """Run one command, repairing the eval cache once for the named defect."""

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
            label="run Nix",
            env=environment,
        )

    return nix.run_repairing_eval_cache(attempt, warn=_printer().warn).returncode


def _printer() -> output.Printer:
    """Return this process's printers under the name of the script that ran it."""
    label = os.environ.get(_LABEL_VARIABLE)
    return output.Printer(
        command=label if bool(label) else _OWN_LABEL,
        palette=output.palette(),
        stdout=sys.stdout,
        stderr=sys.stderr,
    )
