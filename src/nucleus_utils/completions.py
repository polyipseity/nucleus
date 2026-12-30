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

import os
import stat
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from nucleus.core import cli as core_cli
from nucleus.core import process, stream
from nucleus.core.cli import Parsed, UsageError
from nucleus_logs import activity
from nucleus_utils.spec import COMMAND_SPEC

if sys.platform != "win32":
    import grp
    import pwd

"""Public API of this module."""
__all__ = ("Generation", "run")

"""The completion directory, relative to the home directory."""
_COMPLETIONS_DIR = Path(".local/share/zsh/completions")

"""The integration name used for activity logs, terminal lines, and stream labels."""
_INTEGRATION = "completions"

"""The structured event log identity for completion activity."""
_EVENT_LOG = "shell-completions.events"

"""The permission mode used when a new completion file has no safe existing mode."""
_DEFAULT_MODE = 0o644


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
    reporter = _reporter()
    try:
        target.mkdir(parents=True, exist_ok=True)
    except OSError as error:
        _report_error(
            reporter,
            kind="deployment",
            target_path=target,
            message=f"could not create completions directory: {error}",
        )
        return 1
    failed = False
    for generation, binary in zip(_GENERATIONS, binaries, strict=True):
        if not _generate_if_stale(Path(binary), target, generation, reporter):
            failed = True
    if not _deploy_committed(Path(directory), target, reporter):
        failed = True
    return 1 if failed else 0


def _reporter() -> activity.Reporter:
    """Return the completion activity reporter."""
    return activity.Reporter(_INTEGRATION, _EVENT_LOG)


def _generate_if_stale(
    binary: Path,
    target: Path,
    generation: Generation,
    reporter: activity.Reporter,
) -> bool:
    """Write one tool's completion file unless it is newer than its binary.

    Returns whether the call site is sound. A rejected subcommand or a child
    this process cannot start leaves the existing target intact, so the next
    activation retries rather than trusting a missing or empty completion.
    """
    completion = target / f"_{generation.name}"
    if not binary.is_file():
        message = f"generating {completion.name}: no such binary {binary}"
        _report_error(
            reporter,
            kind="generation",
            target_path=completion,
            message=message,
            tool=generation.name,
        )
        return False
    if completion.is_file() and completion.stat().st_mtime > binary.stat().st_mtime:
        _report_outcome(
            reporter,
            kind="generation",
            target_path=completion,
            outcome="unchanged",
            message=f"unchanged {completion.name}",
            tool=generation.name,
            show=False,
        )
        return True
    try:
        completed = stream.run(
            [str(binary), *generation.arguments],
            display=stream.Display.LIVE,
            label=_INTEGRATION,
            check=False,
            out=sys.stderr,
            err=sys.stderr,
        )
    except OSError as error:
        # WHY a warning instead of a failure: an unstartable child means the tool is
        # broken or unprovisioned, the same class as a rejected subcommand below, so
        # the existing target stays intact and the next activation retries.
        # WHY this call passes neither `timeout=` nor `watch=`: `builtins.TimeoutError`
        # is an `OSError` subclass, so a timeout would land in this branch and be
        # relabelled "could not run" instead of being reported as the timeout it is.
        message = f"generating {completion.name}: could not run, skipping ({error})"
        _report_outcome(
            reporter,
            kind="generation",
            target_path=completion,
            outcome="warning",
            message=message,
            tool=generation.name,
            show=True,
        )
        return True
    if completed.returncode != 0:
        message = (
            f"generating {completion.name}: failed, skipping ({_failure(completed)})"
        )
        _report_outcome(
            reporter,
            kind="generation",
            target_path=completion,
            outcome="warning",
            message=message,
            tool=generation.name,
            show=True,
        )
        return True
    data = completed.stdout.encode("utf-8")
    return _write_content(
        reporter,
        kind="generation",
        target_path=completion,
        data=data,
        tool=generation.name,
        changed_message=f"generated {completion.name}",
        unchanged_message=f"unchanged {completion.name}",
    )


def _failure(completed: process.Completed) -> str:
    """Return the child's last stderr line, or its exit status when silent."""
    lines = [line.strip() for line in completed.stderr.splitlines() if line.strip()]
    if not lines:
        return f"exit {completed.returncode}"
    return lines[-1]


def _deploy_committed(source: Path, target: Path, reporter: activity.Reporter) -> bool:
    """Copy every committed ``_nucleus*`` file into the completion directory.

    WHY copied from the tree rather than generated: the files are committed
    artefacts, and check step 10-completions-fresh already proves them current.
    """
    deployed = 0
    failed = False
    for path in sorted(source.glob("_nucleus*")):
        if not path.is_file():
            continue
        deployed += 1
        try:
            data = path.read_bytes()
        except OSError as error:
            _report_error(
                reporter,
                kind="deployment",
                target_path=target / path.name,
                message=f"could not read {path}: {error}",
            )
            failed = True
            continue
        if not _write_content(
            reporter,
            kind="deployment",
            target_path=target / path.name,
            data=data,
            changed_message=f"deployed {path.name}",
            unchanged_message=f"unchanged {path.name}",
        ):
            failed = True
    if deployed == 0:
        _report_error(
            reporter,
            kind="deployment",
            target_path=target,
            message=f"no committed completions under {source}",
        )
        return False
    return not failed


def _write_content(
    reporter: activity.Reporter,
    *,
    kind: Literal["generation", "deployment"],
    target_path: Path,
    data: bytes,
    changed_message: str,
    unchanged_message: str,
    tool: str | None = None,
) -> bool:
    """Write ``data`` atomically when content differs and log the outcome."""
    try:
        if target_path.is_file() and target_path.read_bytes() == data:
            _report_outcome(
                reporter,
                kind=kind,
                target_path=target_path,
                outcome="unchanged",
                message=unchanged_message,
                tool=tool,
                show=False,
            )
            return True
        _replace_atomic(target_path, data)
    except OSError as error:
        _report_error(
            reporter,
            kind=kind,
            target_path=target_path,
            message=f"could not write {target_path}: {error}",
            tool=tool,
        )
        return False
    _report_outcome(
        reporter,
        kind=kind,
        target_path=target_path,
        outcome="changed",
        message=changed_message,
        tool=tool,
        show=True,
    )
    return True


def _replace_atomic(target: Path, data: bytes) -> None:
    """Replace ``target`` atomically with ``data`` in the same directory."""
    parent = target.parent
    mode = _target_mode(target)
    temp_path: Path | None = None
    try:
        descriptor, name = tempfile.mkstemp(
            prefix=f".{target.name}.", suffix=".tmp", dir=parent
        )
        temp_path = Path(name)
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        _replace_path(temp_path, target, mode)
    except BaseException:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)
        raise


def _replace_path(temp_path: Path, target: Path, mode: int) -> None:
    """Replace ``target`` with ``temp_path``, retrying a Windows read-only target once."""
    try:
        os.replace(temp_path, target)
    except PermissionError:
        if sys.platform != "win32" or not target.exists():
            raise
        current = stat.S_IMODE(target.stat().st_mode)
        os.chmod(target, current | stat.S_IWRITE)
        try:
            os.replace(temp_path, target)
        except OSError:
            os.chmod(target, current)
            raise
    os.chmod(target, mode)


def _target_mode(target: Path) -> int:
    """Return the mode the target keeps after ``_replace_path`` replaces it."""
    if not target.exists():
        return _DEFAULT_MODE
    current = stat.S_IMODE(target.stat().st_mode)
    if current & stat.S_IRUSR and current & stat.S_IWUSR:
        return current
    return _DEFAULT_MODE


def _report_outcome(
    reporter: activity.Reporter,
    *,
    kind: Literal["generation", "deployment"],
    target_path: Path,
    outcome: Literal["changed", "unchanged", "warning", "error"],
    message: str,
    show: bool,
    tool: str | None = None,
) -> None:
    """Append one completion record and its plain log line."""
    record = reporter.completion(
        kind=kind,
        target=str(target_path),
        outcome=outcome,
        tool=tool if kind == "generation" else None,
        message=message,
    )
    reporter.record(record, message=message, show=show)


def _report_error(
    reporter: activity.Reporter,
    *,
    kind: Literal["generation", "deployment"],
    target_path: Path,
    message: str,
    tool: str | None = None,
) -> None:
    """Report one actionable completion error to terminal and activity logs."""
    detail = _diagnostic(target_path, message)
    record = reporter.completion(
        kind=kind,
        target=str(target_path),
        outcome="error",
        tool=tool if kind == "generation" else None,
        message=detail,
    )
    reporter.record(record, message=detail, show=True)


def _diagnostic(target: Path, message: str) -> str:
    """Return an actionable diagnostic with path, parent, mode, and owner details."""
    parent = target.parent
    parts = [message, f"target={target}", f"parent={parent}"]
    try:
        parent_mode = stat.S_IMODE(parent.stat().st_mode)
    except OSError:
        parent_mode = None
    if parent_mode is not None:
        parts.append(f"parent_mode={parent_mode:04o}")
    owner = _owner(parent)
    if owner is not None:
        parts.append(f"owner={owner}")
    return "; ".join(parts)


def _owner(path: Path) -> str | None:
    """Return the uid/gid and names for ``path`` when available."""
    try:
        info = path.stat()
    except OSError:
        return None
    uid = getattr(info, "st_uid", None)
    gid = getattr(info, "st_gid", None)
    if uid is None or gid is None:
        return None
    user = str(uid)
    group = str(gid)
    if sys.platform != "win32":
        if hasattr(pwd, "getpwuid"):
            try:
                user = f"{pwd.getpwuid(int(uid)).pw_name}({uid})"
            except KeyError, OSError:
                user = str(uid)
        if hasattr(grp, "getgrgid"):
            try:
                group = f"{grp.getgrgid(int(gid)).gr_name}({gid})"
            except KeyError, OSError:
                group = str(gid)
    return f"{user}:{group}"
