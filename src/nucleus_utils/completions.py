"""``install-zsh-completions``: generate and deploy the zsh completion files.

Positional arguments: the nine tool binaries whose completions are generated, in
the order ``bat bun fd gh opencode ruff rustup typst uv``, then the directory that
holds the committed ``_nucleus*`` files.

WHY the binaries arrive as arguments instead of PATH lookups: PATH state changes
during activation, so each tool is probed at the Nix store path the caller passes.
A tool whose completion subcommand is missing or broken is skipped with a warning
rather than failing activation; a binary the caller named but the store lacks is a
call-site defect and fails the step.

WHY the omissions: ``cargo-binstall``, ``eza``, and ``prek`` expose no working
completion subcommand in the pinned versions (confirmed 2026-07-01), and ``git``,
``direnv``, ``zoxide``, ``nix``, and ``fzf`` bundle or source their own files.
"""

import shutil
import sys
from dataclasses import dataclass
from pathlib import Path

from nucleus.core import cli as core_cli
from nucleus.core import process, stream
from nucleus.core.cli import Parsed, UsageError
from nucleus_utils.console import error, say, warn
from nucleus_utils.spec import COMMAND_SPEC

"""Public API of this module."""
__all__ = ("Generation", "run")

"""The completion directory, relative to the home directory."""
_COMPLETIONS_DIR = Path(".local/share/zsh/completions")

"""The label every completion command line carries."""
_LABEL = "install-zsh-completions"


@dataclass(frozen=True, slots=True)
class Generation:
    """One tool's completion file and the subcommand that writes it."""

    name: str
    arguments: tuple[str, ...]


"""The generators, in the order the tool arguments arrive."""
_GENERATIONS: tuple[Generation, ...] = (
    Generation("bat", ("--completion", "zsh")),
    Generation("bun", ("completions",)),
    Generation("fd", ("--gen-completions", "zsh")),
    Generation("gh", ("completion", "-s", "zsh")),
    Generation("opencode", ("completion", "zsh")),
    Generation("ruff", ("generate-shell-completion", "zsh")),
    Generation("rustup", ("completions", "zsh")),
    Generation("typst", ("completions", "zsh")),
    Generation("uv", ("generate-shell-completion", "zsh")),
)


def run(parsed: Parsed) -> int:
    """Deploy every completion file, generating each tool's file when stale."""
    binaries = core_cli.values(parsed, "bin")
    directory = core_cli.value(parsed, "dir")
    if len(binaries) != len(_GENERATIONS):
        raise UsageError(
            "install-zsh-completions needs nine tool binaries and one directory",
            core_cli.render_usage(COMMAND_SPEC, command=parsed.command),
        )
    target = Path.home() / _COMPLETIONS_DIR
    target.mkdir(parents=True, exist_ok=True)
    failed = False
    for generation, binary in zip(_GENERATIONS, binaries, strict=True):
        if not _generate_if_stale(Path(binary), target, generation):
            failed = True
    if not _deploy_committed(Path(directory), target):
        failed = True
    if failed:
        return 1
    say("done")
    return 0


def _generate_if_stale(binary: Path, target: Path, generation: Generation) -> bool:
    """Write one tool's completion file unless it is newer than its binary.

    Returns whether the call site is sound. A rejected subcommand leaves no file
    behind, so the next activation retries rather than trusting an empty
    completion.
    """
    completion = target / f"_{generation.name}"
    if not binary.is_file():
        error(f"generating {completion.name}: no such binary {binary}")
        return False
    if completion.is_file() and completion.stat().st_mtime > binary.stat().st_mtime:
        return True
    say(f"generating {completion.name}")
    completed = stream.run(
        [str(binary), *generation.arguments],
        display=stream.Display.LIVE,
        label=_LABEL,
        check=False,
        out=sys.stderr,
        err=sys.stderr,
    )
    if completed.returncode != 0:
        warn(f"generating {completion.name}: failed, skipping ({_failure(completed)})")
        completion.unlink(missing_ok=True)
        return True
    completion.write_text(completed.stdout, encoding="utf-8")
    return True


def _failure(completed: process.Completed) -> str:
    """Return the child's last stderr line, or its exit status when silent."""
    lines = [line.strip() for line in completed.stderr.splitlines() if line.strip()]
    if not lines:
        return f"exit {completed.returncode}"
    return lines[-1]


def _deploy_committed(source: Path, target: Path) -> bool:
    """Copy every committed ``_nucleus*`` file into the completion directory.

    WHY copied from the tree rather than generated: the files are committed
    artefacts, and check step 10-completions-fresh already proves them current.
    """
    deployed = 0
    for path in sorted(source.glob("_nucleus*")):
        if not path.is_file():
            continue
        shutil.copyfile(path, target / path.name)
        deployed += 1
    if deployed == 0:
        error(f"no committed completions under {source}")
        return False
    return True
